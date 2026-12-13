# Tideglass

Glide through three reef mazes, gather every light and stop at the harbor. Each move continues until the next reef. Aim for 21 moves across the three charts.

Use a C++17 compiler and CMake 3.21 or newer. In a Visual Studio x64 developer terminal with Ninja, run

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build
ctest --test-dir build --no-tests=error --output-on-failure
./build/tideglass
```

Enter a direction or a sequence with W, A, S and D. Press Enter to sail. Use U to undo, R to restart this chart and Q to quit. The first light is south of your starting point.

The build also produces `qa_probe` for automated checks. Send one route per line using lowercase `a`, `d`, `w`, `u` and `r`. Each route starts in a fresh straight channel at x=1 with two lights. The program prints the final x position, remaining lights and move count. For example, `ddu` glides right, hits the wall and undoes the glide. The result should be `1,2,0` because the blocked move adds nothing to history.
