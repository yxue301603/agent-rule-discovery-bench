// Host-only adapter to IOHexperimenter 45baf39. No target table in the solver.
// Input is controlled by the host. Output contains privileged fields and must
// never be piped directly to the program proposing bit strings.
#include <cmath>
#include <iomanip>
#include <iostream>
#include <string>
#include <vector>
#include "IOHprofiler_PBO_suite.hpp"

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);
    std::cout << std::setprecision(17);
    PBO_suite suite({1,2,4,5,6,7,8,9,10,11,12,13,14,15,16,17},
                    {1,2,3,4,5,6,51,52,53,54,55},{16,64,100,625});
    int f, n, i;
    while (std::cin >> f >> n >> i) {
        if (f < 1 || f == 3 || f > 17 ||
            !(n == 16 || n == 64 || n == 100 || n == 625) ||
            !((i >= 1 && i <= 6) || (i >= 51 && i <= 55))) return 2;
        auto problem = suite.get_problem(f, i, n);
        if (problem->IOHprofiler_get_evaluations() != 0) return 3;
        const int cap = n*n*(n == 625 ? 5 : 100);
        std::vector<int> bits(n);
        std::string request;
        int calls = 0;
        while (std::cin >> request && request != "-") {
            if (++calls > cap || request.size() != static_cast<size_t>(n)) return 4;
            for (int j = 0; j < n; ++j) {
                if (request[j] != '0' && request[j] != '1') return 5;
                bits[j] = request[j] - '0';
            }
            const double external = problem->evaluate(bits);
            const double internal = problem->IOHprofiler_get_raw_objectives().at(0);
            if (!std::isfinite(external) || !std::isfinite(internal) ||
                problem->IOHprofiler_get_evaluations() != calls) return 6;
            std::cout << calls << ' ' << external << ' ' << internal << std::endl;
        }
        if (!std::cin || request != "-") return 7;
    }
    return std::cin.eof() ? 0 : 8;
}
