#!/bin/sh
# Translates a game's LRL rules (logic, data and server rules) into C++, Java and/or Python:
#
#     ./build_models.sh --pathToGameLogic game_chess --cpp
#     ./build_models.sh --pathToGameLogic game_chess --cpp --java --python      (or --all)
#     ./build_models.sh --pathToGameLogic game_chess                            (only checks the rules)
#
# The code goes to <game>/generated/<language>/{logic/<version>, data/<id>, server/<version>}. See generator/README.md.
exec python3 "$(dirname "$0")/generator/build_models.py" "$@"
