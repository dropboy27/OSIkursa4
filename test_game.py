
import sys
import time
import subprocess
import tempfile
from pathlib import Path
from select import select

if len(sys.argv) not in (3, 4):
    sys.exit("Запуск: python3 load_test.py число_комнат игроков_в_комнате [ходов]")

rooms = int(sys.argv[1])
players = int(sys.argv[2])
rounds = 50
if len(sys.argv) == 4:
    rounds = int(sys.argv[3])
if rooms < 1 or players < 2 or rounds < 1:
    sys.exit("Нужны хотя бы 1 комната, 2 игрока в комнате и 1 ход.")

clients = []


def start(program):
    return subprocess.Popen([Path.cwd() / program], cwd=folder,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)


def send(process, command):
    process.stdin.write((command + "\n").encode())


def read_line(process):
    if not select([process.stdout], [], [], 5)[0]:
        sys.exit(f"Нет ответа от процесса {process.pid} за 5 секунд")
    line = process.stdout.readline().decode().strip()
    if not line:
        sys.exit(f"Процесс {process.pid} закрыл канал")
    return line


def fill_room(team, name):
    while True:
  
        for index, client in enumerate(team):
            if index == 0:
                send(client, f"create {name} {players}")
            else:
                send(client, f"join {name}")
            if read_line(client) != f"Игра {name}. Игроков: {index + 1} из {players}.":
                sys.exit("Не удалось заполнить комнату")

        for client in team:
            while "Игра началась" not in read_line(client):
                pass

        send(team[0], "guess 1234")
        reply = read_line(team[0])
        if reply.startswith("Быков:"):
            return
        if "победил" not in reply:
            sys.exit(reply)
        for client in team[1:]:
            read_line(client)


with tempfile.TemporaryDirectory() as folder:
    server = start("server")
    try:
        read_line(server)  
        for room in range(rooms):
            team = []
            for player in range(players):
                client = start("client")
                clients.append(client)
                team.append(client)
                while "в любом порядке" not in read_line(client):
                    pass

            fill_room(team, f"game{room}")

        print(f"Комнат: {rooms}, игроков в каждой: {players}, всего клиентов: {len(clients)}")

        answers = 0
        start_time = time.monotonic()
        for turn in range(rounds):
            for client in clients:
                send(client, "guess 1234")
            for client in clients:
                reply = read_line(client)
                if not reply.startswith("Быков:"):
                    sys.exit(f"Неожиданный ответ: {reply}")
                answers += 1

        seconds = time.monotonic() - start_time
        print(f"Получено ответов: {answers} из {len(clients) * rounds}")
        print(f"Время выполнения ходов: {seconds:.3f} с")
    finally:
        for process in clients + [server]:
            if process == server and server.poll() is None:
                send(server, "stop")
    
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            process.stdout.close()
