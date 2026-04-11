#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>

#include <atomic>
#include <iostream>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

std::atomic<bool> running(true);
std::atomic<bool> loggedIn(false);
std::string displayName;
int sockfd;

void printMenu() {
    std::cout << "\n=== C++ Client ===" << std::endl;
    std::cout << "1. Login" << std::endl;
    std::cout << "2. Sign Up" << std::endl;
    std::cout << "3. Quit" << std::endl;
    std::cout << "Client Menu> ";
}

void printChatHelp() {
    std::cout << "\nCommands:" << std::endl;
    std::cout << "  /list  -> show online users" << std::endl;
    std::cout << "  /quit  -> exit" << std::endl;
    std::cout << "  anything else will be sent as chat message" << std::endl;
    std::cout << std::endl;
}

void sendLine(const std::string& text) {
    std::string msg = text + "\n";
    send(sockfd, msg.c_str(), msg.size(), 0);
}

void handleServerMessage(const std::string& line) {
    std::vector<std::string> parts;
    std::stringstream ss(line);
    std::string item;

    while (std::getline(ss, item, '|')) {
        parts.push_back(item);
    }

    if (parts.empty()) return;

    if (parts[0] == "INFO" && parts.size() >= 2) {
        std::cout << "[INFO] " << parts[1] << std::endl;
    } else if (parts[0] == "READY") {
        std::cout << "READY" << std::endl;
    } else if (parts[0] == "OK") {
        if (parts.size() == 2) {
            std::cout << "[OK] " << parts[1] << std::endl;
        } else if (parts.size() >= 3) {
            displayName = parts[2];
            loggedIn = true;
            std::cout << "[OK] " << parts[1] << ". Welcome, " << displayName << "." << std::endl;
        }
    } else if (parts[0] == "ONLINE") {
        if (parts.size() >= 2) {
            std::cout << "[INFO] Online users: " << parts[1] << std::endl;
        } else {
            std::cout << "[INFO] Online users: (none)" << std::endl;
        }
    } else if (parts[0] == "CHAT" && parts.size() >= 3) {
        std::cout << "[" << parts[1] << "] " << parts[2] << std::endl;
    } else if (parts[0] == "ERROR" && parts.size() >= 2) {
        std::cout << "[ERROR] " << parts[1] << std::endl;
    } else if (parts[0] == "BYE") {
        std::cout << "Bye." << std::endl;
        running = false;
    } else {
        std::cout << line << std::endl;
    }
}

void receiveLoop() {
    char buffer[2048];
    std::string pending;

    while (running) {
        int bytes = recv(sockfd, buffer, sizeof(buffer) - 1, 0);
        if (bytes <= 0) {
            std::cout << "[INFO] Connection closed." << std::endl;
            running = false;
            break;
        }

        buffer[bytes] = '\0';
        pending += buffer;

        size_t pos;
        while ((pos = pending.find('\n')) != std::string::npos) {
            std::string line = pending.substr(0, pos);
            if (!line.empty() && line.back() == '\r') line.pop_back();
            handleServerMessage(line);
            pending.erase(0, pos + 1);
        }
    }
}

int main(int argc, char* argv[]) {
    std::string serverIp = "10.10.10.2";
    int port = 5000;

    if (argc >= 2) serverIp = argv[1];
    if (argc >= 3) port = std::stoi(argv[2]);

    sockfd = socket(AF_INET, SOCK_STREAM, 0);
    if (sockfd < 0) {
        std::cerr << "Socket creation failed." << std::endl;
        return 1;
    }

    sockaddr_in serverAddr{};
    serverAddr.sin_family = AF_INET;
    serverAddr.sin_port = htons(port);

    if (inet_pton(AF_INET, serverIp.c_str(), &serverAddr.sin_addr) <= 0) {
        std::cerr << "Invalid address." << std::endl;
        return 1;
    }

    if (connect(sockfd, (struct sockaddr*)&serverAddr, sizeof(serverAddr)) < 0) {
        std::cerr << "Connection failed." << std::endl;
        return 1;
    }

    std::thread receiver(receiveLoop);
    receiver.detach();

    usleep(300000);

    while (running && !loggedIn) {
        printMenu();

        std::string choice;
        std::getline(std::cin, choice);

        if (choice == "1") {
            std::string username, password;
            std::cout << "Username: ";
            std::getline(std::cin, username);
            std::cout << "Password: ";
            std::getline(std::cin, password);

            sendLine("LOGIN|" + username + "|" + password);
            usleep(400000);

        } else if (choice == "2") {
            std::string username, password, name;
            std::cout << "New username: ";
            std::getline(std::cin, username);
            std::cout << "New password: ";
            std::getline(std::cin, password);
            std::cout << "Display name: ";
            std::getline(std::cin, name);

            sendLine("SIGNUP|" + username + "|" + password + "|" + name);
            usleep(400000);

        } else if (choice == "3") {
            sendLine("QUIT");
            running = false;
            close(sockfd);
            return 0;
        } else {
            std::cout << "[ERROR] Invalid menu selection" << std::endl;
        }
    }

    if (!running) {
        close(sockfd);
        return 0;
    }

    printChatHelp();

    while (running) {
        std::cout << displayName << "> ";
        std::string input;
        std::getline(std::cin, input);

        if (input == "/list") {
            sendLine("LIST");
        } else if (input == "/quit") {
            sendLine("QUIT");
            running = false;
            break;
        } else if (!input.empty()) {
            sendLine("MSG|" + input);
        }
    }

    close(sockfd);
    return 0;
}
