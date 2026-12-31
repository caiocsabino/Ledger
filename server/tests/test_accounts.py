"""Accounts on the running server (Docker: see run_tests.sh, which turns on LEDGER_DEV_IDENTITIES):

  * identities: link, sign in on another device, one identity per player, one per provider, races;
  * email codes: sent, wrong, used once, rate limited;
  * several devices: every device reads every inbox message, a device that was away reloads instead of being
    flagged, a game is finished on another device, signing devices out;
  * admin recovery: a player who lost every device gets a new token, old tokens stop working, all audited.

    LEDGER_TEST_URL=... LEDGER_TEST_ADMIN_TOKEN=... python test_accounts.py
"""

import os
import sys
import threading
import uuid

from ledger_client import Admin, Api, Client, LocalGame

URL = os.environ.get("LEDGER_TEST_URL", "http://127.0.0.1:18080")
ADMIN_TOKEN = os.environ.get("LEDGER_TEST_ADMIN_TOKEN", "")

FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"), flush=True)
    if not condition:
        FAILURES.append(name)


def section(title):
    print(f"\n-- {title}", flush=True)


def unique(name):
    return f"{name}-{uuid.uuid4().hex[:8]}"


def link(client, provider, credential):
    return client.call("POST", f"/players/{client.id}/identities", {"provider": provider, "credential": credential})


def admin_call(api, method, path, body=None):
    return api.call(method, path, body, ADMIN_TOKEN)


def matchmake(first, second):
    first.request_match()
    status, reply = second.request_match()
    assert reply.get("status") == "matched", reply
    first.catch_up(), second.catch_up()
    return reply["sessionId"]


def test_identities(api, game):
    section("identities")
    status, reply = api.call("GET", "/auth/providers")
    check("the test server has the dev and email providers", status == 200 and {"dev", "email"} <= set(reply["providers"]), reply)
    status, reply = api.call("POST", "/auth/login", {"provider": "apple", "credential": {"idToken": "x.y.z"}})
    check("a provider that is not configured is refused", status == 404 and reply["status"] == "identity_refused", reply)

    alice = unique("alice")
    desktop = Client(api, game, device="desktop")
    status, reply = link(desktop, "dev", {"subject": alice})
    check("link an identity", status == 200 and reply["status"] == "linked", reply)
    status, reply = link(desktop, "dev", {"subject": alice})
    check("linking it again is harmless", status == 200 and reply["status"] == "already", reply)
    status, reply = link(desktop, "dev", {"subject": unique("other")})
    check("one identity per provider", status == 409 and reply["status"] == "provider_taken", reply)
    intruder = Client(api, game)
    status, reply = link(intruder, "dev", {"subject": alice})
    check("an identity signs in to one player only", status == 409 and reply["status"] == "identity_taken", reply)
    status, reply = desktop.call("GET", f"/players/{desktop.id}/identities")
    check("the player lists its identities", status == 200 and [i["provider"] for i in reply["identities"]] == ["dev"], reply)

    phone, status, reply = Client.login(api, game, "dev", {"subject": alice}, device="phone")
    check("sign in on another device: the same player", phone is not None and phone.id == desktop.id, reply)
    check("with its own token", phone is not None and phone.token != desktop.token and phone.session_id != desktop.session_id)
    check("and the stored state", phone is not None and phone.state == desktop.state)
    _, status, reply = Client.login(api, game, "dev", {"subject": unique("nobody")})
    check("an identity without a player is not signed in", status == 404 and reply["status"] == "no_player", reply)
    created, status, reply = Client.login(api, game, "dev", {"subject": unique("new")}, create=True)
    check("with create, a new player is made and linked", created is not None and reply["status"] == "created", reply)

    status, reply = desktop.call("GET", f"/players/{desktop.id}/sessions")
    devices = {s["device"]: s for s in reply.get("sessions", [])}
    check("the player sees its devices", set(devices) == {"desktop", "phone"} and devices["desktop"]["current"]
          and not devices["phone"]["current"], reply)

    section("the same new identity on two devices at once")
    subject, results = unique("race"), []
    barrier = threading.Barrier(8)

    def race():
        barrier.wait()
        results.append(Api(URL).call("POST", "/auth/login", {"provider": "dev", "credential": {"subject": subject}, "create": True}))

    threads = [threading.Thread(target=race) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    ids = {reply.get("playerId") for status, reply in results if status == 200}
    check("8 sign-ins at once: all succeed", all(status == 200 for status, _ in results), results)
    check("and all get the same player", len(ids) == 1, ids)
    status, reply = admin_call(api, "GET", f"/admin/identities/dev?subject={subject}")
    check("the identity points to that player", status == 200 and {reply["playerId"]} == ids, reply)
    return desktop, phone, alice


def test_email(api, game):
    section("email codes")
    email = f"{unique('player')}@example.com"
    status, reply = api.call("POST", "/auth/email/code", {"email": "not an address"})
    check("not an address is refused", status == 400, reply)
    status, sent = api.call("POST", "/auth/email/code", {"email": email})
    check("a code is sent (the test server returns it)", status == 200 and len(sent.get("devCode", "")) == 6, sent)
    status, reply = api.call("POST", "/auth/email/code", {"email": email})
    check("a second code right away is refused", status == 429, reply)
    wrong = "000000" if sent["devCode"] != "000000" else "111111"
    status, reply = api.call("POST", "/auth/login", {"provider": "email", "credential": {"email": email, "code": wrong}, "create": True})
    check("a wrong code is refused", status == 401 and reply["reason"] == "wrong code", reply)
    upper = email.upper()
    player, status, reply = Client.login(api, game, "email", {"email": upper, "code": sent["devCode"]}, create=True)
    check("the right code signs in (the address case does not matter)", player is not None and reply["status"] == "created", reply)
    status, reply = api.call("POST", "/auth/login", {"provider": "email", "credential": {"email": email, "code": sent["devCode"]}})
    check("a code works once", status == 401, reply)
    status, reply = player.call("GET", f"/players/{player.id}/identities")
    check("the address is the identity", status == 200 and reply["identities"][0]["display"] == email, reply)


def test_devices(api, game, admin, desktop, phone):
    section("one player on two devices")
    enemy = Client(api, game, device="enemy")
    match_id = matchmake(desktop, enemy)
    phone.reload()  # the phone was signed in before the match: it catches up
    phone.catch_up()
    check("the phone sees the session the desktop joined", match_id in phone.sessions())

    desktop.move(match_id, 12, 28)     # e2-e4 on the desktop, posted, not synced
    enemy.catch_up()
    enemy.move(match_id, 52, 36)       # e7-e5
    seen = {name: d.wait(2) for name, d in (("desktop", desktop), ("phone", phone))}
    check("both devices get the opponent's action", all(any(m.get("sessionId") == match_id and m.get("type") == "action" for m in msgs)
                                                      for msgs in seen.values()), seen)
    check("the inbox gives each message to a device once", desktop.wait(0) == [] and phone.wait(0) == [])

    # the player leaves the desktop without syncing and goes on with the phone
    stale = list(desktop.pending)
    check("the desktop has unsynced commands", len(stale) > 0)
    phone.reload()
    applied = phone.catch_up()
    check("the phone applies the desktop's posted action and the reply", [a["index"] for _, a in applied] == [0, 1], applied)
    phone.move(match_id, 3, 39)        # Qd1-h5 on the phone
    status, reply = phone.sync()
    check("the phone syncs", status == 200, reply)

    status, reply = desktop.sync()
    check("the desktop's old commands are out of order, from another device",
          status == 409 and reply["status"] == "out_of_order" and reply["sameDevice"] is False, reply)
    check("and that did not flag the player", not admin.player(desktop.id)["flagged"])
    check("the desktop reloads when the player comes back", desktop.resume() is True and desktop.pending == []
          and desktop.state == phone.state)

    # Scholar's mate, white's moves on both devices: 1.e4 e5 2.Qh5 Nc6 3.Bc4 Nf6 4.Qxf7#
    plan = [("enemy", 57, 42), ("desktop", 5, 26), ("enemy", 62, 45)]
    devices = {"desktop": desktop, "phone": phone, "enemy": enemy}
    for name, frm, to in plan:
        device = devices[name]
        if device is not enemy:
            device.resume()
        device.catch_up()
        ok, posted, _ = device.move(match_id, frm, to)
        assert ok and posted[0] == 200, (name, frm, to, posted)
        if device is not enemy:
            device.sync()
    desktop.resume()
    desktop.catch_up()
    ok, posted, _ = desktop.move(match_id, 39, 53)  # Qh5xf7#
    check("the desktop mates with the queen the phone moved", ok and posted[0] == 200 and posted[1]["result"] == "white", posted)
    status, reply = desktop.sync()
    check("the desktop syncs the end of the game", status == 200, reply)
    phone.resume()
    check("the phone has the result too", phone.state == desktop.state and phone.model["totalPoints"] == 3)
    enemy.catch_up()
    status, reply = enemy.sync()
    check("the opponent syncs", status == 200, reply)

    section("a game played on a device that never synced")
    enemy2 = Client(api, game, device="enemy2")
    match2 = matchmake(phone, enemy2)
    for device, frm, to in ((phone, 13, 21), (enemy2, 52, 36), (phone, 14, 30), (enemy2, 59, 31)):  # fool's mate
        device.catch_up()
        ok, posted, _ = device.move(match2, frm, to)
        assert ok and posted[0] == 200, posted
    phone.catch_up()
    check("the phone lost that game locally", phone.session(match2) is None)
    # the phone is lost before it syncs: the desktop must still get that game (and its points)
    check("the desktop has nothing to reload (the phone never synced)", desktop.resume() is False)
    desktop.catch_up()
    status, reply = desktop.sync()
    check("the desktop replays the finished game it never joined", status == 200 and match2 in desktop.joined, reply)
    info = admin.player(desktop.id)
    check("the stored state has both games", desktop.state == info["state"] and desktop.model["totalPoints"] == 3 + 0)
    enemy2.catch_up()
    enemy2.sync()
    replay = admin.replay(desktop.id)
    check("the player still replays from its creation", replay["status"] == "ok", replay)

    section("signing devices out")
    status, reply = phone.call("DELETE", f"/players/{phone.id}/sessions/others")
    check("the phone signs every other device out", status == 200 and reply["count"] >= 1, reply)
    status, reply = desktop.api.call("GET", f"/players/{desktop.id}", token=desktop.token)
    check("the desktop's token stopped working", status == 401, reply)
    status, reply = phone.call("GET", f"/players/{phone.id}")
    check("the phone's still works", status == 200, reply)
    status, reply = phone.call("DELETE", f"/players/{phone.id}/sessions/{desktop.session_id}")
    check("a revoked session cannot be revoked again", status == 404, reply)
    status, reply = enemy.call("DELETE", f"/players/{enemy.id}/sessions/{phone.session_id}")
    check("a player cannot sign out another player's device", status == 404, reply)
    status, reply = phone.call("DELETE", f"/players/{phone.id}/sessions/current")
    check("the phone signs itself out", status == 200)
    status, reply = phone.api.call("GET", f"/players/{phone.id}", token=phone.token)
    check("and its token stops working too", status == 401, reply)
    return desktop


def test_recovery(api, game, admin, player, subject):
    section("admin recovery")
    lost = player.token  # every device of the player is signed out by now
    status, reply = api.call("POST", f"/admin/players/{player.id}/recover", {"reason": "x"}, player.token)
    check("a player token cannot recover", status == 401, reply)
    status, reply = admin_call(api, "POST", f"/admin/players/{player.id}/recover", {})
    check("a recovery needs a reason", status == 400, reply)
    status, reply = admin_call(api, "GET", f"/admin/identities/dev?subject={subject}")
    check("support finds the player by its identity", status == 200 and reply["playerId"] == player.id, reply)

    stored = admin.player(player.id)
    status, recovered = admin_call(api, "POST", f"/admin/players/{player.id}/recover",
                                   {"reason": "ticket 1234: lost phone and desktop", "device": "new laptop"})
    check("the admin issues a new token", status == 200 and recovered["status"] == "recovered", recovered)
    check("with the stored state", recovered.get("state") == stored["state"] and recovered.get("sequence") == stored["sequence"])
    laptop = Client(api, game, device="new laptop", session=recovered)
    status, reply = laptop.call("GET", f"/players/{player.id}")
    check("the new token works", status == 200 and reply["state"] == stored["state"], reply)
    check("the old token does not", api.call("GET", f"/players/{player.id}", token=lost)[0] == 401)

    # the player keeps playing on the new device
    enemy = Client(api, game)
    match_id = matchmake(laptop, enemy)
    laptop.move(match_id, 12, 28)
    status, reply = laptop.sync()
    check("the recovered player plays and syncs", status == 200, reply)

    status, reply = admin_call(api, "POST", f"/admin/players/{player.id}/recover", {"reason": "stolen laptop"})
    check("a second recovery signs the laptop out", status == 200 and reply["revokedSessions"] == 1, reply)
    check("the laptop's token stopped working", api.call("GET", f"/players/{player.id}", token=laptop.token)[0] == 401)
    status, reply = admin_call(api, "POST", f"/admin/players/{player.id}/recover", {"reason": "keep", "revokeSessions": False})
    check("a recovery can keep the other devices", status == 200 and reply["revokedSessions"] == 0, reply)

    section("admin identity changes")
    new_email = f"{unique('support')}@Example.com"
    status, reply = admin_call(api, "POST", f"/admin/players/{player.id}/identities",
                               {"provider": "email", "subject": new_email, "reason": "ticket 1234: checked by video call"})
    check("support links a checked email address", status == 200 and reply["status"] == "linked", reply)
    status, sent = api.call("POST", "/auth/email/code", {"email": new_email})
    signed, status, reply = Client.login(api, game, "email", {"email": new_email, "code": sent.get("devCode", "")}, device="tablet")
    check("the player signs in with it", signed is not None and signed.id == player.id, reply)
    status, reply = admin_call(api, "POST", f"/admin/players/{enemy.id}/identities",
                               {"provider": "email", "subject": new_email, "reason": "mistake"})
    check("an identity of another player cannot be linked", status == 409 and reply["status"] == "identity_taken", reply)
    status, reply = admin_call(api, "POST", f"/admin/players/{player.id}/identities",
                               {"provider": "dev", "subject": unique("replacement"), "reason": "new account", "replace": True})
    check("support can replace an identity", status == 200 and reply["status"] == "linked", reply)
    _, status, reply = Client.login(api, game, "dev", {"subject": subject})
    check("the replaced identity no longer signs in", status == 404, reply)
    status, reply = api.call("DELETE", f"/admin/players/{player.id}/identities/email?reason=ticket", token=ADMIN_TOKEN)
    check("support unlinks an identity", status == 200, reply)

    info = admin.player(player.id)
    actions = [a["action"] for a in info["adminActions"]]
    check("every admin action is in the audit log", actions == ["recover", "recover", "recover", "link_identity", "link_identity",
                                                                "unlink_identity"], actions)
    check("the reasons are kept", info["adminActions"][0]["detail"]["reason"] == "ticket 1234: lost phone and desktop")
    origins = [s["origin"] for s in info["sessions"]]
    check("sessions show how they were made", origins[0] == "created" and "login:dev" in origins and "recovery" in origins
          and "login:email" in origins, origins)
    check("no account change flagged the player", not info["flagged"])
    replay = admin.replay(player.id)
    check("the player still replays from its creation", replay["status"] == "ok", replay)


def main():
    api, admin, game = Api(URL), Admin(URL, ADMIN_TOKEN), LocalGame()
    try:
        status, _ = api.call("GET", "/health")
        assert status == 200, f"no server at {URL}"
        desktop, phone, alice = test_identities(api, game)
        test_email(api, game)
        player = test_devices(api, game, admin, desktop, phone)
        test_recovery(api, game, admin, player, alice)
    finally:
        game.stop()
    print("\n" + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
