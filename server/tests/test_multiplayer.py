"""Multiplayer sessions of more than two players: the server running the tally test game (tests/game_tally, 3 seats).

    LEDGER_TEST_URL=http://127.0.0.1:18080 LEDGER_TEST_ADMIN_TOKEN=... python test_multiplayer.py

run_tests.sh starts a server on game_tally for this one (the other tests run on game_chess). Nothing in the server
knows either game: the seats come from the game's referee, the actions are checked by its rules."""

import os
import sys
import time

from ledger_client import HERE, Admin, Api, Client, LocalGame

URL = os.environ.get("LEDGER_TEST_URL", "http://127.0.0.1:18080")
ADMIN_TOKEN = os.environ.get("LEDGER_TEST_ADMIN_TOKEN", "")
GAME_DIR = os.path.join(HERE, "game_tally")
FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"), flush=True)
    if not condition:
        FAILURES.append(name)


def section(title):
    print(f"\n-- {title}", flush=True)


def group(clients):
    """Every client asks for a session; returns the session id the last request made."""
    replies = [c.request_match()[1] for c in clients]
    for c in clients:
        c.catch_up()
    return replies


def turn_of(client, session_id):
    return client.session(session_id)["model"]["turn"]


def play(clients, session_id, amounts):
    """Whoever's turn it is adds the next amount; everyone else catches up from the server."""
    by_seat = {c.session(session_id)["seat"]: c for c in clients}
    reply = None
    for amount in amounts:
        mover = by_seat[turn_of(clients[0], session_id)]
        ok, posted, _ = mover.act(session_id, "Add", amount=amount)
        assert ok and posted[0] == 200, (amount, ok, posted)
        reply = posted[1]
        for c in clients:
            if c is not mover:
                c.catch_up()
    return reply


def main():
    api, admin = Api(URL), Admin(URL, ADMIN_TOKEN)
    game = LocalGame(game_dir=GAME_DIR, build_dir=os.path.join(os.environ.get("LEDGER_TEST_BUILD_DIR", "/tmp"), "tally"))
    try:
        status, versions = api.call("GET", "/versions")
        check("the server runs the tally game", status == 200 and versions["logicVersions"] == ["1.0.0"]
              and versions["dataVersions"] == ["2027_01_01"], versions)

        section("matchmaking groups as many players as the referee has seats")
        a, b, c, d = (Client(api, game) for _ in range(4))
        replies = group([a, b])
        check("two players wait for the third", [r["status"] for r in replies] == ["waiting", "waiting"], replies)
        status, reply = c.request_match()
        check("the third request makes the session", status == 200 and reply["status"] == "matched", reply)
        sid = reply["sessionId"]
        check("its players are in queue order", reply["players"] == [a.id, b.id, c.id], reply)
        for x in (a, b, c):
            x.catch_up()
        seats = [x.session(sid)["seat"] for x in (a, b, c)]
        check("every player joined with its seat", seats == [0, 1, 2], seats)
        messages = a.wait(1)
        check("every player is told about the session", any(m.get("type") == "session" and m["sessionId"] == sid
                                                             and m["players"] == [a.id, b.id, c.id] for m in messages), messages)
        status, reply = d.request_match()
        check("a fourth player waits for the next group", reply.get("status") == "waiting", reply)
        status, reply = d.call("DELETE", f"/players/{d.id}/matchmaking")
        check("and can leave the queue", status == 200, reply)

        section("the referee and the rules check every action")
        status, reply = b.post_action(sid, b.action(sid, "Add", amount=1))
        check("a seat whose turn it is not is refused by the referee", status == 403 and reply["status"] == "not_allowed", reply)
        status, reply = a.post_action(sid, a.action(sid, "Add", amount=4))
        check("an action the rules refuse is illegal", status == 422 and reply["status"] == "illegal_action", reply)
        status, reply = d.post_action(sid, a.action(sid, "Add", amount=1))
        check("a player outside the session cannot act in it", status == 404, reply)

        play([a, b, c], sid, [3, 2])          # a: 3, b: 2 (total 5)
        info = c.server_session(sid)
        check("the server's copy has the actions of every seat", [x["seat"] for x in info["actionList"]] == [0, 1], info)
        check("every copy agrees", a.session(sid)["model"] == b.session(sid)["model"] == c.session(sid)["model"])

        section("syncs check every player's copy against the server's actions")
        for x in (a, b):
            status, reply = x.sync()
            check(f"player {x.id} syncs", status == 200, reply)
        _, _, unposted = c.act(sid, "Add", amount=1, send=False)
        status, reply = c.sync()
        check("an own action that was not posted is not a desync", status == 409 and reply["status"] == "action_not_posted", reply)
        status, reply = c.post_action(sid, unposted)
        status, reply = c.sync()
        check("after posting it the sync is accepted", status == 200, reply)
        a.catch_up(), b.catch_up()

        reply = play([a, b, c], sid, [3, 1])  # a: 3 (total 9), b: 1 (total 10): seat 1 wins
        check("the referee's result ends the session", reply["result"] == "seat 1", reply)
        check("it is over for every player", all(x.session(sid) is None for x in (a, b, c)))
        points = [x.model["points"] for x in (a, b, c)]
        check("the winner got the data's points", points == [0, 2, 0], points)
        status, reply = a.post_action(sid, {"m_modelID": sid, "m_timestamp": int(time.time()), "m_sequenceNumber": 5,
                                            "m_commandID": "Add", "amount": 1})
        check("no action after the end", status == 409 and reply["status"] == "session_finished", reply)
        for x in (a, b, c):
            status, reply = x.sync()
            check(f"player {x.id} syncs the end", status == 200, reply)
            stored = admin.player(x.id)
            check(f"player {x.id}: the server stored its state", stored["state"] == x.state and not stored["flagged"])
            replay = admin.replay(x.id)
            check(f"player {x.id}: replay from creation matches", replay["status"] == "ok", replay)

        section("cheating in a session of three")
        e, f, g = (Client(api, game) for _ in range(3))
        group([e, f, g])
        sid2 = e.server_sessions()[0]["sessionId"]
        play([e, f, g], sid2, [2])            # e: 2
        # g says f added 3 (f never did): g's own copy accepts it, the server's records do not
        g.issue("ApplySessionAction", m_sessionID=sid2, m_seat=1, m_action=g.action(sid2, "Add", amount=3))
        status, reply = g.sync()
        check("an action another player never made is a desync", status == 409 and "never made" in reply.get("reason", ""), reply)
        ok, posted, f_action = f.act(sid2, "Add", amount=1)   # f really adds 1
        check("f's action is accepted", ok and posted[0] == 200, posted)
        # e applies f's action with 3 instead of 1 (its own copy accepts that too)
        e.issue("ApplySessionAction", m_sessionID=sid2, m_seat=1, m_action={**f_action, "amount": 3})
        status, reply = e.sync()
        check("a changed action of another player is a desync", status == 409 and "differs" in reply.get("reason", ""), reply)
        status, reply = f.sync()
        check("the honest player is not affected", status == 200 and not admin.player(f.id)["flagged"], reply)
        h = Client(api, game)
        h.issue("JoinSession", m_sessionID=sid2, m_players=[h.id, f.id, g.id])
        status, reply = h.sync()
        check("taking a seat in another session is a desync", status == 409 and reply["status"] == "desync", reply)
    finally:
        game.stop()
    print("\n" + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
