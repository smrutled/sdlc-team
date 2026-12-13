#pragma once
#include <array>
#include <string>
#include <vector>

namespace tide {
using Map = std::array<std::string, 7>;
struct Chart {
    const char* name;
    int par;
    Map water;
};

inline const Chart charts[] = {
    {"Sunrise Inlet", 3, {"###########", "#.........#", "#...#...#.#", "#...#.#.#.#",
                          "#*.....*..#", "##.....##O#", "###########"}},
    {"Glass Narrows", 7, {"###########", "#......##.#", "#...#.....#", "#..*......#",
                          "#...#.....#", "##.#**...O#", "###########"}},
    {"Last Light", 11, {"###########", "#.....#...#", "#.*#......#", "##....*...#",
                        "#...#*....#", "#......*.O#", "###########"}}
};

struct State {
    Map water;
    int x = 1, y = 1, moves = 0;
    int remaining() const;
    bool docked() const;
    bool sail(char key);
};

class Voyage {
    State origin;
    State current;
    std::vector<State> history;
public:
    explicit Voyage(const Map& map) : origin{map}, current(origin) {}
    const State& view() const { return current; }
    bool command(char key);
};
}
