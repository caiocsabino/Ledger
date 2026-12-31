#!/usr/bin/env python3
"""Game worker in Python: the same command line and socket protocol as the C++ one (ledger/cpp/src/main.cpp).

    worker.py --logic DIR --data DIR [--server DIR] --logicVersion V --dataVersion ID [--dataDir DIR] --socket PATH
    worker.py --logic DIR --data DIR [--server DIR] --logicVersion V --dataVersion ID --dumpData | --info

DIR are the generated Python folders of one logic version, one data version and the logic's server rules
(<game>/generated/python/{logic/<version>, data/<id>, server/<version>}). It knows nothing about the game: it only
uses GAME (a ledger.Game) and REFEREE (a ledger.Referee) from the generated modules.
"""
import json
import os
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from ledger import IssueResult, LedgerManager, SelectDataAndVersionCommand  # noqa: E402
from lrl_support import JsonError  # noqa: E402

MAX_U64 = (1 << 64) - 1
GAME = REFEREE = None
LOGIC_VERSION = DATA_VERSION = ""


def dumps(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def failure(error):
    return {"ok": False, "error": error, "applied": 0, "executed": [], "switchTo": None}


def player_reply(applied, executed, switch_to, player, error=None):
    reply = {"ok": error is None}
    if error is not None:
        reply["error"] = error
    reply.update(applied=applied, executed=executed, switchTo=switch_to, playerModel=player.serialize())
    return reply


def create_player(player_id):
    player = GAME.create_player(player_id)
    player.init_versions(LOGIC_VERSION, DATA_VERSION)
    return player_reply(0, [], None, player)


def simulate(player_json, commands, max_timestamp):
    try:
        player = GAME.load_player(json.loads(player_json))
    except (ValueError, JsonError) as e:
        return failure("invalid player model: %s" % e)
    if player.get_logic_version() != LOGIC_VERSION or player.get_data_version() != DATA_VERSION:
        return failure("player model uses %s/%s, this worker is %s/%s" % (player.get_logic_version(), player.get_data_version(),
                                                                          LOGIC_VERSION, DATA_VERSION))
    if not isinstance(commands, list):
        return failure("commands must be an array")
    manager = LedgerManager()
    manager.initialize_with_model(player)
    manager.set_max_accepted_timestamp(max_timestamp)
    applied, executed, switch_to, error = 0, [], None, None
    for command_json in commands:
        command, error = GAME.create_command(command_json) if isinstance(command_json, dict) else (None, "command invalid: expected object")
        if command is None:
            break
        if command.get_sequence_number() < 0:
            error = "command without a sequence number"
            break
        issued = manager.issue_command_ex(command, command.get_timestamp(), command.get_sequence_number())
        if not IssueResult.consumes_sequence_number(issued):
            error = "command rejected by the ledger (code %d)" % issued
            break
        applied += 1
        executed.append(issued == IssueResult.EXECUTED)
        if isinstance(command, SelectDataAndVersionCommand) and issued == IssueResult.EXECUTED:
            switch_to = {"data": command.get_data(), "version": command.get_version()}
            break
    return player_reply(applied, executed, switch_to, player, None if error is None else "command %d: %s" % (applied, error))


def session_reply(ok, error, executed, reason, session, result, action):
    reply = {"ok": ok}
    if not ok:
        reply["error"] = error
    reply["executed"] = executed
    if reason:
        reply["reason"] = reason
    reply.update(session=session, result=result, action=action)
    return reply


def apply_session_action(session_json, session_id, seat, action_json):
    if not GAME.has_sessions() or REFEREE is None:
        return session_reply(False, "this game has no sessions", False, "", "", "", "")
    if not 0 <= seat < REFEREE.seats():
        return session_reply(False, "invalid seat", False, "", "", "", "")
    try:
        session = GAME.create_session(session_id, REFEREE.seats()) if session_json == "" else GAME.load_session(json.loads(session_json))
    except (ValueError, JsonError) as e:
        return session_reply(False, "invalid session: %s" % e, False, "", "", "", "")
    if session.get_model_id() != session_id:
        return session_reply(False, "session id mismatch", False, "", "", "", "")
    action, error = GAME.create_session_command(action_json) if isinstance(action_json, dict) else (None, "expected object")
    if action is None:
        return session_reply(False, "invalid action: %s" % error, False, "", "", "", "")
    before = session.serialize()
    result = REFEREE.result(session)
    if result != "ongoing":
        return session_reply(True, "", False, "finished", before, result, "")
    if not REFEREE.can_act(session, seat):
        return session_reply(True, "", False, "not_allowed", before, result, "")
    manager = LedgerManager()
    manager.initialize_with_model(session)
    action.set_seat(seat)
    issued = manager.issue_command_ex(action, action.get_timestamp(), action.get_sequence_number())
    if issued != IssueResult.EXECUTED:
        return session_reply(True, "", False, "illegal" if issued == IssueResult.FAILED else "rejected", before, result, "")
    return session_reply(True, "", True, "", session.serialize(), REFEREE.result(session), action.serialize())


def info():
    return {"ok": True, "logicVersion": LOGIC_VERSION, "dataVersion": DATA_VERSION, "sessions": GAME.has_sessions() and REFEREE is not None,
            "seats": REFEREE.seats() if REFEREE is not None else 0}


def is_int(v):
    return type(v) is int


def handle(line):
    try:
        request = json.loads(line)
    except ValueError as e:
        return failure("invalid request: %s" % e)
    if not isinstance(request, dict):
        return failure("request must be an object")
    if "info" in request:
        return info()
    if "session" in request:
        if not isinstance(request["session"], str) or not is_int(request.get("sessionId")) or not is_int(request.get("seat")) \
                or "action" not in request or not 0 <= request["sessionId"] <= 0xFFFFFFFF:
            return session_reply(False, "a session request needs session, sessionId, seat and action", False, "", "", "", "")
        return apply_session_action(request["session"], request["sessionId"], request["seat"], request["action"])
    if "newPlayerId" in request:
        if not is_int(request["newPlayerId"]) or not 0 <= request["newPlayerId"] <= 0xFFFFFFFF:
            return failure("invalid newPlayerId")
        return create_player(request["newPlayerId"])
    if not isinstance(request.get("playerModel"), str) or "commands" not in request:
        return failure("expected newPlayerId, or playerModel and commands")
    max_timestamp = request.get("maxTimestamp", MAX_U64 - 1)
    if not is_int(max_timestamp) or not 0 <= max_timestamp <= MAX_U64:
        return failure("invalid maxTimestamp")
    return simulate(request["playerModel"], request["commands"], max_timestamp)


def handle_safely(line):
    try:
        return handle(line)
    except Exception as e:  # a bug in the game rules (an index out of range...) must not stop the worker
        return failure("worker error: %s: %s" % (type(e).__name__, e))


def serve(path):
    if os.path.exists(path):
        os.unlink(path)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(64)
    while True:
        connection, _ = server.accept()
        with connection:
            data = b""
            while not data.endswith(b"\n"):
                chunk = connection.recv(1 << 20)
                if not chunk:
                    break
                data += chunk
            if data.endswith(b"\n"):
                connection.sendall((dumps(handle_safely(data.decode("utf-8"))) + "\n").encode("utf-8"))


def parse_args(argv):
    args, i = {}, 0
    while i < len(argv):
        name = argv[i]
        if not name.startswith("--"):
            raise SystemExit("unexpected argument %s" % name)
        if i + 1 < len(argv) and not argv[i + 1].startswith("--"):
            args[name], i = argv[i + 1], i + 2
        else:
            args[name], i = "", i + 1
    return args


def main(argv):
    global GAME, REFEREE, LOGIC_VERSION, DATA_VERSION
    args = parse_args(argv)
    for flag in ("--server", "--data", "--logic"):  # game_server imports game_logic, which imports game_data
        if args.get(flag):
            sys.path.insert(0, os.path.abspath(args[flag]))
    import game_logic
    try:
        import game_server
        REFEREE = game_server.REFEREE
    except ImportError:
        REFEREE = None
    GAME = game_logic.GAME
    LOGIC_VERSION, DATA_VERSION = args.get("--logicVersion", ""), args.get("--dataVersion", "")
    if "--dumpData" in args:
        print(GAME.default_data_json())
        return 0
    if "--info" in args:
        print(dumps(info()))
        return 0
    path = os.path.join(args.get("--dataDir", "data"), DATA_VERSION + ".json")
    try:
        with open(path, encoding="utf-8") as f:
            GAME.load_data(json.load(f))
    except (OSError, ValueError, JsonError) as e:
        print("cannot load %s: %s" % (path, e), file=sys.stderr)
        return 2
    if "--socket" in args:
        serve(args["--socket"])
        return 1
    if "--newPlayerId" in args:
        reply = create_player(int(args["--newPlayerId"]))
        with open(os.path.join(args.get("--outDir", "."), args["--newPlayerId"] + ".json"), "w", encoding="utf-8") as f:
            f.write(reply["playerModel"])
        return 0
    if "--playerModel" in args and "--commandsToApply" in args:
        with open(args["--playerModel"], encoding="utf-8") as f:
            state = f.read()
        with open(args["--commandsToApply"], encoding="utf-8") as f:
            commands = json.load(f)
        reply = simulate(state, commands, int(args.get("--maxTimestamp", MAX_U64 - 1)))
        if reply.get("playerModel"):
            with open(args.get("--output", "result.json"), "w", encoding="utf-8") as f:
                f.write(reply.pop("playerModel"))
        print(dumps(reply))
        return 0 if reply["ok"] else 1
    print("usage: see the top of ledger/python/worker.py", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
