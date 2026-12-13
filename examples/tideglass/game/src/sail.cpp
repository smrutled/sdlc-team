#include "tide.h"
#include <algorithm>

namespace tide {
int State::remaining() const {
    int total = 0;
    for (const auto& row : water)
        total += static_cast<int>(std::count(row.begin(), row.end(), '*'));
    return total;
}

bool State::docked() const {
    return water[y][x] == 'O' && remaining() == 0;
}

bool State::sail(char key) {
    const int dx = (key == 'd') - (key == 'a');
    const int dy = (key == 's') - (key == 'w');
    if ((!dx && !dy) || docked() || water[y + dy][x + dx] == '#') return false;
    while (water[y + dy][x + dx] != '#') {
        x += dx;
        y += dy;
        if (water[y][x] == '*') water[y][x] = '.';
    }
    ++moves;
    return true;
}
}
