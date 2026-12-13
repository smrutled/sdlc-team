#include "tide.h"
#include <iostream>
#include <stdexcept>

// Keep checks active in Release builds.
void require(bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
}

int main(int argc, char** argv) try {
    if (argc != 2) return 2;
    std::string name = argv[1];
    tide::Voyage v(tide::charts[0].water);
    const auto& s = v.view();
    if (name == "drift") {
        require(v.command('s') && s.x == 1 && s.y == 4 && s.moves == 1, "Stop before the reef");
        require(s.remaining() == 1, "Collect a light on the last tile");
    } else if (name == "reef") {
        require(!v.command('w') && !v.command('!') && !v.command('u'), "Invalid commands must not create history");
        require(s.moves == 0 && s.remaining() == 2, "Blocked moves must be free");
    } else if (name == "crossing") {
        auto map = s.water;
        map[1] = "#.**...*..#";
        tide::Voyage path(map);
        require(path.command('d') && path.view().remaining() == 2, "Collect all three lights crossed in one glide");
        require(path.command('a') && path.view().remaining() == 2, "Collected lights must stay gone");
    } else if (name == "undo") {
        v.command('s');
        v.command('w');
        require(v.command('u') && s.y == 4 && s.moves == 1, "Undo restores the previous move");
        require(v.command('u') && s.water == tide::charts[0].water && s.moves == 0, "Restore lights and move count");
        require(!v.command('u'), "History ends at the start");
    } else if (name == "restart") {
        v.command('s');
        v.command('r');
        require(!v.command('u') && s.y == 1 && s.moves == 0 && s.remaining() == 2, "Restart clears history");
    } else if (name == "harbor") {
        v.command('d');
        v.command('s');
        require(s.water[s.y][s.x] == 'O' && !s.docked(), "Harbor stays locked while lights remain");
    } else if (name == "campaign") {
        const std::string routes[] = {"sds", "sdwdsad", "dsawdwdawsd"};
        int i = 0;
        for (const auto& chart : tide::charts) {
            tide::Voyage level(chart.water);
            for (char c : routes[i++]) require(level.command(c), "Every par move must be legal");
            require(level.view().moves == chart.par && level.view().docked(), "Complete each chart at par");
            require(!level.command('a'), "Docked vessels cannot sail");
        }
    } else return 2;
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
