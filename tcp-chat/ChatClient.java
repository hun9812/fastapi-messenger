import java.io.*;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.util.Scanner;

public class ChatClient {
    private static volatile boolean running = true;
    private static volatile boolean loggedIn = false;
    private static volatile String displayName = "";
    private static final Object LOCK = new Object();

    private static void safePrint(String s) {
        synchronized (LOCK) {
            System.out.println(s);
        }
    }

    private static void printMenu() {
        safePrint("");
        safePrint("=== Java Client ===");
        safePrint("1. Login");
        safePrint("2. Sign Up");
        safePrint("3. Quit");
        System.out.print("Client Menu> ");
    }

    private static void printChatHelp() {
        safePrint("");
        safePrint("Commands:");
        safePrint("  /list  -> show online users");
        safePrint("  /quit  -> exit");
        safePrint("  anything else will be sent as chat message");
        safePrint("");
    }

    private static void handleServerMessage(String line) {
        String[] parts = line.split("\\|", 3);
        String type = parts[0];

        switch (type) {
            case "INFO":
                if (parts.length >= 2) safePrint("[INFO] " + parts[1]);
                break;
            case "READY":
                safePrint("READY");
                break;
            case "OK":
                if (parts.length == 2) {
                    safePrint("[OK] " + parts[1]);
                } else if (parts.length == 3) {
                    displayName = parts[2];
                    loggedIn = true;
                    safePrint("[OK] " + parts[1] + ". Welcome, " + displayName + ".");
                }
                break;
            case "ONLINE":
                if (parts.length >= 2) safePrint("[INFO] Online users: " + parts[1]);
                else safePrint("[INFO] Online users: (none)");
                break;
            case "CHAT":
                if (parts.length == 3) safePrint("[" + parts[1] + "] " + parts[2]);
                break;
            case "ERROR":
                if (parts.length >= 2) safePrint("[ERROR] " + parts[1]);
                break;
            case "BYE":
                safePrint("Bye.");
                running = false;
                break;
            default:
                safePrint(line);
        }
    }

    public static void main(String[] args) {
        String serverIp = "127.0.0.1";
        int serverPort = 5000;

        if (args.length >= 1) serverIp = args[0];
        if (args.length >= 2) serverPort = Integer.parseInt(args[1]);

        try (
            Socket socket = new Socket(serverIp, serverPort);
            BufferedReader in = new BufferedReader(
                new InputStreamReader(socket.getInputStream(), StandardCharsets.UTF_8));
            PrintWriter out = new PrintWriter(
                new OutputStreamWriter(socket.getOutputStream(), StandardCharsets.UTF_8), true);
            Scanner scanner = new Scanner(System.in)
        ) {
            Thread receiver = new Thread(() -> {
                try {
                    String line;
                    while (running && (line = in.readLine()) != null) {
                        handleServerMessage(line);
                    }
                } catch (IOException e) {
                    // handled below, like a connection the server closed normally
                }
                if (running) safePrint("[INFO] Connection closed. Press Enter to exit.");
                running = false;
            });
            receiver.setDaemon(true);
            receiver.start();

            Thread.sleep(300);

            while (running && !loggedIn) {
                printMenu();
                String choice = scanner.nextLine().trim();

                if (choice.equals("1")) {
                    System.out.print("Username: ");
                    String username = scanner.nextLine().trim();

                    System.out.print("Password: ");
                    String password = scanner.nextLine().trim();

                    out.println("LOGIN|" + username + "|" + password);
                    Thread.sleep(400);

                } else if (choice.equals("2")) {
                    System.out.print("New username: ");
                    String username = scanner.nextLine().trim();

                    System.out.print("New password: ");
                    String password = scanner.nextLine().trim();

                    System.out.print("Display name: ");
                    String name = scanner.nextLine().trim();

                    out.println("SIGNUP|" + username + "|" + password + "|" + name);
                    Thread.sleep(400);

                } else if (choice.equals("3")) {
                    out.println("QUIT");
                    running = false;
                    break;
                } else {
                    safePrint("[ERROR] Invalid menu selection");
                }
            }

            if (!running) return;

            printChatHelp();

            while (running) {
                System.out.print(displayName + "> ");
                String input = scanner.nextLine().trim();

                if (!running) {
                    break;
                } else if (input.equals("/list")) {
                    out.println("LIST");
                } else if (input.equals("/quit")) {
                    out.println("QUIT");
                    running = false;
                    break;
                } else if (!input.isEmpty()) {
                    out.println("MSG|" + input);
                }
            }

        } catch (Exception e) {
            System.out.println("Error: " + e.getMessage());
        }
    }
}
