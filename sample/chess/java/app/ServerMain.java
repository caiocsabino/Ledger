package app;

import chess.Chess;
import sync.Policy;
import sync.Server;
import sync.HttpService;

public final class ServerMain {
    public static void main(String[] args) throws Exception {
        int port = 8081;
        Policy p = new Policy();
        for (int i = 0; i < args.length; i++) {
            if (args[i].equals("--port")) port = Integer.parseInt(args[++i]);
            else if (args[i].equals("--allow-cheats")) p.allowCheats = true;
            else { System.err.println("usage: ServerMain [--port 8081] [--allow-cheats]"); System.exit(2); }
        }
        HttpService.start(new Server(new Chess.GameImpl(), p), port);
        System.out.println("java chess server listening on " + port);
        Thread.currentThread().join();
    }
}
