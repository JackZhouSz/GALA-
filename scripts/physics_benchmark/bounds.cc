// Ordered broad phase for placement_recorder 1.8.2 component_separation.
// Return the first 2049 potentially overlapping component pairs in the same
// order as the nested Python loop: the checker returns unknown on pair 2049.
#include <algorithm>
#include <numeric>
#include <vector>

namespace {
struct Box {
    double q[6];  // lower xyz, upper xyz
};

struct Node {
    Box bounds;
    int begin, end;
};

class Tree {
    std::vector<Node> nodes;
    std::vector<int> order;
    const Box* boxes;

    static bool intersects(const Box& a, const Box& b) {
        for (int k = 0; k < 3; ++k) {
            if (a.q[k+3] < b.q[k] - 1e-7 || b.q[k+3] < a.q[k] - 1e-7)
                return false;
        }
        return true;
    }

    void build(int index, int begin, int end) {
        Node& node = nodes[index];
        node.begin = begin;
        node.end = end;
        node.bounds = boxes[order[begin]];
        auto& q = node.bounds.q;
        for (int i = begin + 1; i < end; ++i) {
            const auto& child = boxes[order[i]].q;
            for (int k = 0; k < 3; ++k) {
                q[k] = std::min(q[k], child[k]);
                q[k+3] = std::max(q[k+3], child[k+3]);
            }
        }
        if (end - begin <= 10) return;
        int axis = 0;
        for (int k = 1; k < 3; ++k) {
            if (q[k+3] - q[k] > q[axis+3] - q[axis]) axis = k;
        }
        int mid = (begin + end) / 2;
        std::nth_element(order.begin()+begin, order.begin()+mid, order.begin()+end,
            [&](int u, int v) {
                const auto& x = boxes[u].q;
                const auto& y = boxes[v].q;
                return x[axis]+x[axis+3] < y[axis]+y[axis+3];
            });
        build(2*index, begin, mid);
        build(2*index+1, mid, end);
    }

public:
    Tree(const Box* data, int n) : nodes(4*n), order(n), boxes(data) {
        std::iota(order.begin(), order.end(), 0);
        build(1, 0, n);
    }

    void query(int index, const Box& b, std::vector<int>& out) const {
        const Node& node = nodes[index];
        if (!intersects(b, node.bounds)) return;
        if (node.end - node.begin <= 10) {
            for (int j = node.begin; j < node.end; ++j) {
                if (intersects(b, boxes[order[j]])) out.push_back(order[j]);
            }
            return;
        }
        query(2*index, b, out);
        query(2*index+1, b, out);
    }
};
}  // namespace

extern "C" int join_boxes(const Box* a, int n, const Box* b, int m, int* out) {
    if (!n || !m) return 0;
    Tree tree(b, m);
    int count = 0;
    std::vector<int> candidates;
    for (int i = 0; i < n; ++i) {
        candidates.clear();
        tree.query(1, a[i], candidates);
        std::sort(candidates.begin(), candidates.end());
        for (int j : candidates) {
            out[2*count] = i;
            out[2*count+1] = j;
            if (++count == 2049) return count;
        }
    }
    return count;
}
