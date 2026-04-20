#include <cppy/cppy.h>
#include <nanobind/nanobind.h>
#include <nanobind/stl/vector.h>
#include <vector>

// using namespace cppy;
namespace nb = nanobind;

struct V3 {
    float x, y, z;
};
struct Edg {
    V3 a, b;
};
struct Tri {
    V3 a, b, c;
};

std::vector<int> add_lists(const std::vector<int>& a, const std::vector<int>& b) {
    if (a.size() != b.size()) {
        throw nb::value_error("lists a and b are not of the same size");
    }
    std::vector<int> result(a.size());
    for (size_t i = 0; i < a.size(); ++i) {
        result[i] = a[i] + b[i];
    }
    return result;
}

NB_MODULE(example, m) {
    m.def("add_lists", &add_lists);
}