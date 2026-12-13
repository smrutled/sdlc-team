#include "tide.h"
#include <cctype>
#include <iostream>
#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#else
#include <unistd.h>
#endif

bool terminal() {
#ifdef _WIN32
    HANDLE out = GetStdHandle(STD_OUTPUT_HANDLE);
    DWORD mode;
    return GetConsoleMode(out, &mode) && SetConsoleMode(out, mode | ENABLE_VIRTUAL_TERMINAL_PROCESSING);
#else
    return isatty(STDOUT_FILENO);
#endif
}

const bool color = terminal();
const char* ink(const char* code) { return color ? code : ""; }
const char* reset = ink("\033[0m");
const char* sea = ink("\033[38;5;80m");
const char* sun = ink("\033[1;38;5;221m");

void draw(const tide::Chart& chart, const tide::State& s, int level) {
    std::cout << ink("\033[2J\033[H") << "\n    " << sun << "T I D E G L A S S" << sea
              << "    /    0" << level << "   " << chart.name << reset << "\n\n";
    for (int y = 0; y < 7; ++y) {
        std::cout << "    ";
        for (int x = 0; x < 11; ++x) {
            char tile = (s.x == x && s.y == y) ? '@' : s.water[y][x];
            switch (tile) {
                case '#': std::cout << ink("\033[38;5;60m") << "[==]"; break;
                case '*': std::cout << sun << "  * "; break;
                case '@': std::cout << ink("\033[1;97m") << " <@>"; break;
                case 'O': std::cout << sea << " (O)"; break;
                default: std::cout << ink("\033[38;5;31m") << "  . ";
            }
        }
        std::cout << reset << '\n';
    }
    std::cout << "\n    " << sea << "Moves " << s.moves << " / par " << chart.par
              << "     " << sun << "Lights left " << s.remaining() << reset << "\n";
}

int main() {
    int total = 0, level = 0;
    for (const auto& chart : tide::charts) {
        tide::Voyage voyage(chart.water);
        ++level;
        while (true) {
            draw(chart, voyage.view(), level);
            if (voyage.view().docked()) break;
            std::cout << "\n    Glide to the next reef. Sweep up every *\n"
                         "    and stop at the harbor (O).\n\n"
                         "    WASD sail   U undo   R restart   Q quit\n"
                         "    Enter a move or a route > " << std::flush;
            std::string input;
            if (!std::getline(std::cin, input)) return 0;
            for (unsigned char c : input) {
                char key = static_cast<char>(std::tolower(c));
                if (key == 'q') return 0;
                voyage.command(key);
                if (voyage.view().docked()) break;
            }
        }
        total += voyage.view().moves;
    }
    std::cout << "\n    " << sun << "All three harbors lit!" << reset
              << "   Total moves " << total << " / par 21\n\n";
}
