"""Проверка настоящих процессов server и client под Linux. Нужен только Python 3."""
import argparse
import csv
import itertools
import os
from pathlib import Path
import re
import select
import subprocess
import tempfile
import time

numbers = [str(n) for n in range(1000, 10000) if len(set(str(n))) == 4]


def score(secret, guess):
    bulls = sum(left == right for left, right in zip(secret, guess))
    cows = len(set(secret) & set(guess)) - bulls
    return bulls, cows


def send(process, command):
    process.stdin.write((command + "\n").encode())


def receive(process, expected=""):
    while b"\n" not in process.pending:
        if not select.select([process.stdout], [], [], 5)[0]:
            raise TimeoutError(f"PID {process.pid} не ответил за 5 с, ожидалось {expected}")
        data = os.read(process.stdout.fileno(), 4096)
        if not data:
            raise RuntimeError(f"PID {process.pid} закрыл канал, ожидалось {expected}")
        process.pending += data
    line, process.pending = process.pending.split(b"\n", 1)
    line = line.decode()
    if expected not in line:
        raise ValueError(f"PID {process.pid}: ожидалось {expected!r}, получено {line!r}")
    return line


def parse_score(line):
    match = re.fullmatch(r"Быков: (\d), коров: (\d)\.", line)
    if not match:
        raise ValueError(line)
    return int(match[1]), int(match[2])


def open_room(team, name):
    for index, player in enumerate(team):
        if index == 0:
            send(player, f"create {name} {len(team)}")
        else:
            send(player, f"join {name}")
        for member in team[:index + 1]:
            receive(member, f"Игра {name}. Игроков: {index + 1} из {len(team)}.")
    for member in team:
        receive(member, "Игра началась")


def check_commands(team):
    first, second, third = team
    for command, expected in [("find", "Нет доступных"), ("create test 1", "Формат"),
                              ("create test 2", "1 из 2")]:
        send(first, command)
        receive(first, expected)
    send(second, "create test 2")
    receive(second, "уже есть")
    send(first, "guess 1234")
    receive(first, "не все")
    send(second, "join test")
    for player in [first, second]:
        receive(player, "2 из 2")
        receive(player, "Игра началась")
    send(third, "join test")
    receive(third, "заполнена")
    for command, expected in [("guess 1123", "разные"), ("guess 0123", "Первая"),
                              ("guess 12a4", "только цифры"), ("x" * 300, "Слишком длинная")]:
        send(second, command)
        receive(second, expected)
    while True:
        send(first, "guess 1023")
        before = receive(first)
        if "победил" not in before:
            break
        receive(second, before)
        open_room([first, second], "test")
    send(second, "leave")
    receive(second, "вне игры")
    receive(first, "Игрок вышел")
    send(first, "guess 1023")
    receive(first, "не все")
    send(third, "find")
    for player in [first, third]:
        receive(player, "Игра test. Игроков: 2 из 2.")
        receive(player, "Игра началась")
    send(first, "guess 1023")
    after = receive(first, "Быков:")
    if before != after:
        raise ValueError("Ответ изменился после замены игрока")
    send(first, "1234")
    receive(first, "Вы уже в игре")
    for player in [first, third]:
        send(player, "leave")
        receive(player, "вне игры")
        if player == first:
            receive(third, "Игрок вышел")
    open_room(team, "test")
    for index, player in enumerate(team):
        send(player, "leave")
        receive(player, "вне игры")
        for member in team[index + 1:]:
            receive(member, "Игрок вышел")
    print("Команды, замена игрока и повторное создание комнаты: OK.", after)


def finish_room(team, history):
    possible = numbers
    for guess, result in dict.fromkeys(history):
        possible = [number for number in possible if score(number, guess) == result]
        if len(possible) <= 1:
            break
    while possible:
        guess = possible[0]
        send(team[0], "guess " + guess)
        line = receive(team[0])
        if "победил" in line:
            expected = f"Игрок {team[0].pid} победил! Число: {guess}. Игра завершена."
            if line != expected:
                raise ValueError(line)
            for member in team[1:]:
                receive(member, expected)
            for attempt, result in history:
                if score(guess, attempt) != result:
                    raise ValueError(f"Число {guess}, ход {attempt}, ответ {result}")
            return
        result = parse_score(line)
        history.append((guess, result))
        possible = [n for n in possible[1:] if score(n, guess) == result]
    raise ValueError("Ответы противоречат друг другу")


def play(clients, rooms, players, rounds):
    teams = [clients[i * players:(i + 1) * players] for i in range(rooms)]
    histories = []
    attempts = []
    for index, team in enumerate(teams):
        name = f"room{index}"
        while True:
            open_room(team, name)
            send(team[0], "guess 1234")
            line = receive(team[0])
            if "победил" not in line:
                break
            for member in team[1:]:
                receive(member, line)
        result = parse_score(line)
        histories.append([("1234", result)])
        attempts.append([n for n in numbers if len(set(n) & set("1234")) != sum(result)])

    replies = 0
    start = time.monotonic()
    for turn in range(rounds):
        batch = []
        for index, team in enumerate(teams):
            options = attempts[index]
            for position, member in enumerate(team):
                guess = options[(turn * players + position + index * 97) % len(options)]
                send(member, "guess " + guess)
                batch.append((member, index, guess))
        for member, index, guess in batch:
            histories[index].append((guess, parse_score(receive(member))))
            replies += 1
    seconds = time.monotonic() - start
    for team, history in zip(teams, histories):
        finish_room(team, history)
    return replies, seconds


def run(build, rooms, players, rounds):
    processes = []
    with tempfile.TemporaryDirectory() as directory:
        def launch(name):
            process = subprocess.Popen([str(build / name)], cwd=directory, bufsize=0,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT)
            processes.append(process)
            process.pending = b""
            return process

        try:
            server = launch("server")
            receive(server, "Сервер запущен")
            clients = []
            for index in range(rooms * players):
                client = launch("client")
                clients.append(client)
                while "в любом порядке" not in receive(client):
                    pass
            count = sum(path.is_fifo() for path in Path(directory).glob("*.fifo"))
            if count != len(clients) + 1:
                raise ValueError("Неверное количество FIFO")
            if rounds == 0:
                check_commands(clients)
                replies, seconds = 0, 0
            else:
                replies, seconds = play(clients, rooms, players, rounds)
            for client in clients:
                send(client, "quit")
                status = client.wait(timeout=5)
                extra = client.pending + client.stdout.read()
                if status or extra:
                    raise ValueError(f"Неожиданный вывод или ошибка клиента {client.pid}: {extra.decode()}")
            send(server, "stop")
            status = server.wait(timeout=5)
            extra = server.pending + server.stdout.read()
            if status or extra:
                raise ValueError(f"Ошибка сервера: {extra.decode()}")
            if list(Path(directory).glob("*.fifo")):
                raise ValueError("Остались FIFO")
            return count, replies, seconds
        finally:
            # При сбое завершаем только процессы, созданные этим тестом.
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait()
                process.stdin.close()
                process.stdout.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--rooms", type=int)
    parser.add_argument("--players", type=int)
    parser.add_argument("--rounds", type=int, default=50)
    parser.add_argument("--csv", default="results.csv")
    args = parser.parse_args()
    build = args.build.resolve()
    cases = [(1, 2), (1, 8), (1, 32), (4, 8), (8, 4), (16, 2), (16, 4), (32, 2)]
    if args.rooms is not None or args.players is not None:
        if not args.rooms or args.rooms < 1 or not args.players or args.players < 2:
            parser.error("Нужны --rooms от 1 и --players от 2")
        cases = [(args.rooms, args.players)]
    if not all((build / name).is_file() for name in ["server", "client"]):
        parser.error(f"Нет server или client в {build}. Соберите проект или задайте --build")
    if args.rounds < 1:
        parser.error("Нужно хотя бы 1 раунд")
    run(build, 1, 3, 0)
    with open(args.csv, "w", newline="", encoding="utf-8-sig") as output:
        writer = csv.writer(output, delimiter=";")
        writer.writerow(["Комнат", "Игроков в комнате", "Клиентов", "FIFO", "Раундов",
                         "Ходов", "Проверено ответов", "Ошибок", "Секунд на раунды"])
        for rooms, players in cases:
            count, replies, seconds = run(build, rooms, players, args.rounds)
            moves = rooms * players * args.rounds
            writer.writerow([rooms, players, rooms * players, count, args.rounds,
                             moves, replies, moves - replies, f"{seconds:.4f}"])
            output.flush()
            print(f"{rooms} комн. по {players} чел.: {replies} ответов проверено, {seconds:.4f} с, OK")
    print("Все проверки пройдены.", args.csv)
