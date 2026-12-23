#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <signal.h>
#include <poll.h>
#include <sys/random.h>
#include <errno.h>
#include <limits.h>

typedef struct {
    pid_t client_pid;
    char command[256];
} Request;

void send_message(pid_t client_pid, const char *text)
{
    char path[64];
    snprintf(path, sizeof(path), "client_%d.fifo", client_pid);
    int channel = open(path, O_WRONLY | O_NONBLOCK);
    if (channel == -1) {
        perror("open client");
        return;
    }

    if (write(channel, text, strlen(text)) == -1) {
        perror("write client");
    }
    close(channel);
}

typedef struct {
    char name[32];
    int limit;
    int count;
    pid_t *players;
    char secret[5];
} Game;

Game *games = NULL;
size_t room_count = 0;

void print_help(void)
{
    puts("create name 3  - создать игру на троих, включая себя");
    puts("join name      - войти по имени игры");
    puts("find           - найти свободную игру");
    puts("guess 1234     - попробовать угадать число");
    puts("leave          - покинуть игру");
    puts("quit           - закрыть клиент");
    puts("Начать можно, когда соберутся все игроки. Ходить можно в любом порядке.");
}

int generate_number(char secret[5])
{
    int position = 0;
    secret[0] = '\0';
    while (position < 4) {
        unsigned char value;
        if (getrandom(&value, sizeof(value), 0) != 1) {
            perror("getrandom");
            return -1;
        }
        if (value >= 250) {
            continue;
        }
        char digit = '0' + value % 10;
        if ((position == 0 && digit == '0') || strchr(secret, digit) != NULL) {
            continue;
        }
        secret[position] = digit;
        position++;
        secret[position] = '\0';
    }
    return 0;
}

void notify_players(Game *game, const char *text)
{
    for (int index = 0; index < game->count; index++) {
        send_message(game->players[index], text);
    }
}

void handle_request(Request request)
{
    char command[16] = "";
    char argument[32] = "";
    char extra[32] = "";
    char unexpected[2];
    char message[256];
    pid_t player = request.client_pid;

    int fields = sscanf(request.command, "%15s %31s %31s %1s",command, argument, extra, unexpected);

    Game *current = NULL;
    int position = -1;
    for (size_t room = 0; room < room_count; room++) {
        for (int index = 0; index < games[room].count; index++) {
            if (games[room].players[index] == player) {
                current = &games[room];
                position = index;
            }
        }
    }

    if (strcmp(command, "leave") == 0 || strcmp(command, "quit") == 0) {
        if (current != NULL) {
            for (int index = position; index < current->count - 1; index++) {
                current->players[index] = current->players[index + 1];
            }
            current->count--;
            if (current->count == 0) {
                free(current->players);
                current->players = NULL;
            } else {
                notify_players(current, "Игрок вышел. Ждём замену. Число осталось прежним.\n");
            }
        }
        if (strcmp(command, "leave") == 0) {
            send_message(player, "Вы вне игры. Доступны create, join и find.\n");
        }
        return;
    }

    if (strcmp(command, "guess") == 0) {
        if (current == NULL) {
            send_message(player, "Сначала войдите в игру.\n");
            return;
        }
        if (current->count < current->limit) {
            send_message(player, "Ещё не все игроки подключились.\n");
            return;
        }

        if (fields != 2 || strlen(argument) != 4 || argument[0] == '0') {
            send_message(player, "Пример хода: guess 1234. Первая цифра не ноль.\n");
            return;
        }
        for (int index = 0; index < 4; index++) {
            char digit = argument[index];
            if (digit < '0' || digit > '9') {
                send_message(player, "В числе допустимы только цифры.\n");
                return;
            }
            for (int previous = 0; previous < index; previous++) {
                if (argument[previous] == digit) {
                    send_message(player, "Нужны четыре разные цифры.\n");
                    return;
                }
            }
        }

        int bulls = 0;
        int cows = 0;
        for (int index = 0; index < 4; index++) {
            if (argument[index] == current->secret[index]) {
                bulls++;
            } else if (strchr(current->secret, argument[index]) != NULL) {
                cows++;
            }
        }

        if (bulls == 4) {
            snprintf(message, sizeof(message),"Игрок %d победил! Число: %s. Игра завершена.\n", player, argument);
            notify_players(current, message);
            free(current->players);
            current->players = NULL;
            current->count = 0;
        } else {
            snprintf(message, sizeof(message), "Быков: %d, коров: %d.\n", bulls, cows);
            send_message(player, message);
        }
        return;
    }

    if (current != NULL) {
        send_message(player, "Вы уже в игре. Для выхода введите leave.\n");
        return;
    }

    Game *selected = NULL;
    if (strcmp(command, "create") == 0) {
        errno = 0;
        char *end;
        long limit = strtol(extra, &end, 10);
        if (fields != 3 || errno == ERANGE || *end != '\0' || limit < 2 || limit > INT_MAX) {
            send_message(player, "Формат: create имя количество (минимум 2 игрока).\n");
            return;
        }

        for (size_t room = 0; room < room_count; room++) {
            if (games[room].count == 0) {
                if (selected == NULL) {
                    selected = &games[room];
                }
            } else if (strcmp(games[room].name, argument) == 0) {
                send_message(player, "Игра с таким именем уже есть.\n");
                return;
            }
        }
        if (selected == NULL) {
            Game *new_games = realloc(games, (room_count + 1) * sizeof(Game));
            if (new_games == NULL) {
                send_message(player, "Не хватает памяти для комнаты.\n");
                return;
            }
            games = new_games;
            selected = &games[room_count];
            selected->count = 0;
            selected->players = NULL;
            room_count++;
        }
        snprintf(selected->name, sizeof(selected->name), "%s", argument);
        selected->limit = (int)limit;
        if (generate_number(selected->secret) == -1) {
            send_message(player, "Не удалось загадать число.\n");
            return;
        }
    } else if (strcmp(command, "join") == 0 && fields == 2) {
        for (size_t room = 0; room < room_count; room++) {
            if (games[room].count > 0 && strcmp(games[room].name, argument) == 0) {
                selected = &games[room];
                break;
            }
        }
        if (selected == NULL || selected->count == selected->limit) {
            send_message(player, "Игра не найдена или уже заполнена.\n");
            return;
        }
    } else if (strcmp(command, "find") == 0 && fields == 1) {
        for (size_t room = 0; room < room_count; room++) {
            if (games[room].count > 0 && games[room].count < games[room].limit) {
                selected = &games[room];
                break;
            }
        }
        if (selected == NULL) {
            send_message(player, "Нет доступных игр. Создайте свою через create.\n");
            return;
        }
    } else {
        send_message(player, "Команды: create имя 2, join имя, find, guess 1234, leave, quit.\n");
        return;
    }

    pid_t *new_players = realloc(selected->players, (selected->count + 1) * sizeof(pid_t));
    if (new_players == NULL) {
        send_message(player, "Не хватает памяти для игрока.\n");
        return;
    }
    selected->players = new_players;
    selected->players[selected->count] = player;
    selected->count++;
    snprintf(message, sizeof(message), "Игра %s. Игроков: %d из %d.\n",selected->name, selected->count, selected->limit);
    notify_players(selected, message);
    if (selected->count == selected->limit) {
        notify_players(selected, "Игра началась. Введите guess и четыре разные цифры.\n");
    }
}

int run_server(void)
{
    if (mkfifo("server.fifo", 0600) == -1) {
        perror("mkfifo server");
        return 1;
    }

    int channel = open("server.fifo", O_RDWR);
    if (channel == -1) {
        perror("open server");
        unlink("server.fifo");
        return 1;
    }

    puts("Сервер запущен. Для остановки введите stop.");
    struct pollfd sources[2];
    sources[0].fd = channel;
    sources[0].events = POLLIN;
    sources[1].fd = STDIN_FILENO;
    sources[1].events = POLLIN;

    while (1) {

        if (poll(sources, 2, -1) == -1) {
            perror("poll");
            break;
        }
        if (sources[1].revents & (POLLIN | POLLHUP)) {
            char line[64];
            if (fgets(line, sizeof(line), stdin) == NULL) {
                sources[1].fd = -1;
            } else if (strcmp(line, "stop\n") == 0) {
                break;
            }
        }
        if (sources[0].revents & POLLIN) {
            Request request;
            ssize_t count = read(channel, &request, sizeof(request));
            if (count == -1) {
                perror("read server");
                break;
            }
            if (count == sizeof(request)) {
                request.command[sizeof(request.command) - 1] = '\0';
                handle_request(request);
            }
        }
    }

    for (size_t room = 0; room < room_count; room++) {
        free(games[room].players);
    }
    free(games);
    close(channel);
    unlink("server.fifo");
    return 0;
}

int run_client(void)
{
    Request request = {0};
    request.client_pid = getpid();
    char path[64];
    snprintf(path, sizeof(path), "client_%d.fifo", request.client_pid);
    int server = open("server.fifo", O_WRONLY | O_NONBLOCK);
    if (server == -1) {
        perror("open server");
        return 1;
    }
    if (mkfifo(path, 0600) == -1) {
        perror("mkfifo client");
        close(server);
        return 1;
    }
    int personal = open(path, O_RDWR);
    if (personal == -1) {
        
        perror("open client");
        close(server);
        unlink(path);
        return 1;
    }

    struct pollfd sources[2];
    sources[0].fd = STDIN_FILENO;
    sources[0].events = POLLIN;
    sources[1].fd = personal;
    sources[1].events = POLLIN;

    setbuf(stdin, NULL);
    print_help();

    while (1) {

        if (poll(sources, 2, -1) == -1) {
            perror("poll");
            break;
        }

        if (sources[1].revents & POLLIN) {
            char buffer[1024];
            ssize_t count = read(personal, buffer, sizeof(buffer) - 1);
            if (count <= 0) {
                perror("read client");
                break;
            }
            buffer[count] = '\0';
            printf("%s", buffer);
        }

        if (sources[0].revents & (POLLIN | POLLHUP)) {
            if (fgets(request.command, sizeof(request.command), stdin) == NULL) {
                snprintf(request.command, sizeof(request.command), "quit");
            } else if (strchr(request.command, '\n') == NULL && !feof(stdin)) {
                int symbol = getchar();
                while (symbol != '\n' && symbol != EOF) {
                    symbol = getchar();
                }
                puts("Слишком длинная команда.");
                continue;
            }
            request.command[strcspn(request.command, "\r\n")] = '\0';

            if (write(server, &request, sizeof(request)) != sizeof(request)) {
                perror("write server");
                break;
            }
            if (strcmp(request.command, "quit") == 0) {
                break;
            }
        }
    }

    close(personal);
    close(server);
    unlink(path);
    return 0;
}

int main(void)
{

    signal(SIGPIPE, SIG_IGN);
    setbuf(stdout, NULL);

#ifdef SERVER
    return run_server();
#else
    printf("Ваш номер игрока: %d\n", getpid());
    return run_client();
#endif
}
