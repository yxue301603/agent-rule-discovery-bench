// Compatibility fixture only. The old code supplies every objective and transformation.
// Only the pre-existing F1 Fit assignment is requested, no Test evaluation.
#include <iomanip>
#include <iostream>
#include <vector>
#include "IOHprofiler_PBO_suite.hpp"

int main() {
  PBO_suite suite({1},{1,2,3,4,5,6,51,52,53,54,55},{16,64,100,625});
  std::cout << std::setprecision(17);
  for (const int n : {16,64,100,625}) {
    for (const int i : {1,2,3,4,5,6,51,52,53,54,55}) {
      auto problem=suite.get_problem("OneMax",i,n);
      for (int k=0;k<3;k++) {
        std::vector<int> bits(n);
        for (int j=0;j<n;j++) bits[j]= k==0 ? 0 : k==1 ? 1 : (j%2);
        double y=problem->evaluate(bits);
        std::cout << n << ',' << i << ',' << k << ',' << y << '\n';
      }
    }
  }
}
