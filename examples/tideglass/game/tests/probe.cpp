#include "tide.h"
#include <iostream>

// A simple channel exposes movements, pickup and history as observable state.
// Each request starts with a new voyage. Expectations stay with the runner.
int main() {
    const tide::Map channel = {"###########", "#..*.*....#", "###########", "###########",
                               "###########", "###########", "###########"};
    std::string route;
    while (std::getline(std::cin, route)) {
        if (route.empty() || route.find_first_not_of("adwur") != std::string::npos) return 2;
        tide::Voyage voyage(channel);
        for (char key : route) voyage.command(key);
        const auto& state = voyage.view();
        std::cout << state.x << ',' << state.remaining() << ',' << state.moves << '\n';
    }
    return std::cin.eof() ? 0 : 1;
}
