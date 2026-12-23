cmake_minimum_required(VERSION 3.16)
project(OSIkursa4 LANGUAGES C)

add_compile_options(-std=c2x -Wall -Wextra)

add_executable(server main.c)
target_compile_definitions(server PRIVATE SERVER)

add_executable(client main.c)
