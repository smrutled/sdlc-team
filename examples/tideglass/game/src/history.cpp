#include "tide.h"

namespace tide {
bool Voyage::command(char key) {
    if (key == 'r') {
        current = origin;
        history.clear();
        return true;
    }
    if (key == 'u') {
        if (history.empty()) return false;
        current = history.back();
        history.pop_back();
        return true;
    }
    State before = current;
    if (!current.sail(key)) return false;
    history.push_back(before);
    return true;
}
}
