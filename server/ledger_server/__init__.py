"""Ledger game server: creates player models, verifies client syncs by replaying their commands in the game's
workers (generated from its LRL rules, in C++, Java or Python), does matchmaking and referees multiplayer sessions.
It knows nothing about any game."""
