"""The game's rules give the same results in every language they are generated in (no server needed).

    python test_runtimes.py

The LRL rules of game_chess are translated to C++, Java and Python (build_models.sh). This builds the workers of
every logic + data version in each language and runs the same requests on them: creating players, the commands of
testSample/opera_game.json, the server's copy of a session with its referee (legal, illegal, refused and late
actions), a version switch and broken input. Every reply must be byte for byte the same in all of them: a player
that synced from a C++ client must verify on a Python or Java server and the other way around.

A language whose tools are missing here (javac, a C++ compiler) is skipped with a note."""

import json
import os
import shutil
import sys

from ledger_client import HERE, REPO, LocalGame

SAMPLE = os.path.join(HERE, "testSample", "opera_game.json")
NO_TIME_LIMIT = 2 ** 64 - 2
FAILURES = []


def check(name, condition, detail=""):
    print(("ok   " if condition else "FAIL ") + name + ("" if condition else f"  {detail}"), flush=True)
    if not condition:
        FAILURES.append(name)


def available(runtime):
    if runtime == "java":
        return shutil.which("javac") and shutil.which("java")
    if runtime == "cpp":
        return shutil.which(os.environ.get("CXX", "c++"))
    return True


def requests(catalog, sample):
    """(name, logic, data, request) for every pair the catalog has."""
    out = []
    for logic, data in sorted(catalog.workers):
        tag = f"{logic}/{data}"
        out.append((f"{tag} new player", logic, data, {"newPlayerId": 4242}))
        out.append((f"{tag} info", logic, data, {"info": True}))
    # the sample game: both players, the logic and data it was recorded with
    logic, data = sample["logicVersion"], sample["dataVersion"]
    for role, player in sample["players"].items():
        out.append((f"sample {role}: all commands", logic, data,
                    {"playerModel": player["initialState"], "commands": player["commands"], "maxTimestamp": NO_TIME_LIMIT}))
        out.append((f"sample {role}: commands past maxTimestamp", logic, data,
                    {"playerModel": player["initialState"], "commands": player["commands"], "maxTimestamp": player["commands"][5]["m_timestamp"]}))
        broken = [dict(c) for c in player["commands"][:3]]
        broken[2]["m_unknownField"] = 1
        out.append((f"sample {role}: an unknown field", logic, data, {"playerModel": player["initialState"], "commands": broken,
                                                                     "maxTimestamp": NO_TIME_LIMIT}))
        switch = {"m_modelID": player["id"], "m_timestamp": 5, "m_sequenceNumber": 0, "m_commandID": "SelectDataAndVersion",
                  "m_data": "2026_12_29", "m_version": "2.0.0"}
        out.append((f"sample {role}: a version switch", logic, data, {"playerModel": player["initialState"], "commands": [switch],
                                                                     "maxTimestamp": NO_TIME_LIMIT}))
    out.append(("an invalid player model", logic, data, {"playerModel": "{\"m_modelID\":", "commands": [], "maxTimestamp": 1}))
    white = sample["players"]["white"]
    nested = [dict(c) for c in white["commands"][:3]]
    nested[2] = {**nested[2], "m_action": {**nested[2]["m_action"], "extra": 1}}
    out.append(("an unknown field in a session action", logic, data, {"playerModel": white["initialState"], "commands": nested,
                                                                       "maxTimestamp": NO_TIME_LIMIT}))
    unknown_action = [dict(c) for c in white["commands"][:3]]
    unknown_action[2] = {**unknown_action[2], "m_action": {**unknown_action[2]["m_action"], "m_commandID": "NoSuch"}}
    out.append(("an unknown session command", logic, data, {"playerModel": white["initialState"], "commands": unknown_action,
                                                             "maxTimestamp": NO_TIME_LIMIT}))
    state = json.loads(white["initialState"])
    state["bogus"] = 1
    out.append(("an unknown field in the player model", logic, data, {"playerModel": json.dumps(state), "commands": [], "maxTimestamp": 1}))
    unknown_command = {**white["commands"][0], "m_commandID": "NoSuchCommand"}
    out.append(("an unknown player command", logic, data, {"playerModel": white["initialState"], "commands": [unknown_command],
                                                            "maxTimestamp": NO_TIME_LIMIT}))
    return out


def session_requests(pool, logic, data, sample):
    """The server's copy of the sample session, action by action, plus actions the referee or the rules refuse."""
    replies, state = [], ""
    sid = sample["sessionId"]
    for posted in sample["actions"]:
        wrong_seat = {"session": state, "sessionId": sid, "seat": 1 - posted["seat"], "action": posted["action"]}
        replies.append(("wrong seat", pool.request(logic, data, wrong_seat)))
        illegal = {**posted["action"], "moverIndex": 63 if posted["seat"] == 0 else 0, "targetIndex": 27}
        replies.append(("illegal", pool.request(logic, data, {"session": state, "sessionId": sid, "seat": posted["seat"], "action": illegal})))
        reply = pool.request(logic, data, {"session": state, "sessionId": sid, "seat": posted["seat"], "action": posted["action"]})
        replies.append((f"action {posted['index']}", reply))
        if not reply.get("executed"):
            break
        state = reply["session"]
    late = {**sample["actions"][0]["action"], "m_sequenceNumber": len(sample["actions"])}
    replies.append(("after the end", pool.request(logic, data, {"session": state, "sessionId": sid, "seat": 0, "action": late})))
    unknown = {**sample["actions"][0]["action"], "m_commandID": "NoSuchCommand"}
    replies.append(("unknown command", pool.request(logic, data, {"session": "", "sessionId": sid, "seat": 0, "action": unknown})))
    replies.append(("bad seat", pool.request(logic, data, {"session": "", "sessionId": sid, "seat": 9, "action": sample["actions"][0]["action"]})))
    return replies


def canonical(reply):
    """The reply as text to compare. A JSON syntax error keeps only its kind ("invalid player model"): the JSON
    parsers of the languages word their details differently. Every other error must be worded the same."""
    error = reply.get("error")
    if isinstance(error, str) and error.startswith(("invalid player model", "invalid session", "invalid request")) \
            and "unknown field" not in error and "missing field" not in error:
        reply = {**reply, "error": error.split(":")[0]}
    return json.dumps(reply, sort_keys=True)


def main():
    with open(SAMPLE) as f:
        sample = json.load(f)
    build_root = os.environ.get("LEDGER_TEST_BUILD_DIR") or os.path.join(REPO, "build", "test-client")
    results = {}
    for runtime in ("cpp", "java", "python"):
        if not available(runtime):
            print(f"skip {runtime}: its tools are not installed here")
            continue
        game = LocalGame(build_dir=build_root, workers=1, runtime=runtime)
        try:
            out = {}
            for name, logic, data, request in requests(game.catalog, sample):
                out[name] = canonical(game.pool.request(logic, data, request))
            for logic, data in sorted(game.catalog.workers):
                for i, (name, reply) in enumerate(session_requests(game.pool, logic, data, sample)):
                    out[f"{logic}/{data} session {i}: {name}"] = canonical(reply)
            out["data JSONs"] = json.dumps({d: game.catalog.data_json(d) for d in game.catalog.data_versions})
            results[runtime] = out
        finally:
            game.stop()
        print(f"{runtime}: {len(out)} replies")

    check("at least two languages to compare", len(results) >= 2, list(results))
    reference_name = next(iter(results), None)
    if reference_name:
        reference = results[reference_name]
        sample_white = json.loads(reference["sample white: all commands"])
        check("the sample replays to its recorded final state", sample_white.get("playerModel") == sample["players"]["white"]["finalState"],
              sample_white)
        check("the sample session ends as recorded", any(f'"result": "{sample["result"]}"' in v and '"executed": true' in v
                                                         for k, v in reference.items() if k.startswith(f"{sample['logicVersion']}/{sample['dataVersion']} session")))
        for runtime, out in results.items():
            if runtime == reference_name:
                continue
            differ = [k for k in reference if out.get(k) != reference[k]]
            check(f"{runtime} gives the same {len(reference)} replies as {reference_name}", not differ,
                  {k: (reference[k][:300], out.get(k, "")[:300]) for k in differ[:3]})
    print("\n" + (f"{len(FAILURES)} FAILED: {FAILURES}" if FAILURES else "ALL PASSED"))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
