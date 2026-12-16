// Capped closest distance between each pair of polyline routes, over all input
// poses. Each path has the same number of vertices, in world coordinates (mm).
#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <vector>

namespace {
using Vec = std::array<double, 3>;
Vec sub(const Vec &a, const Vec &b) {
  return {a[0] - b[0], a[1] - b[1], a[2] - b[2]};
}
Vec add(const Vec &a, double s, const Vec &b) {
  return {a[0] + s * b[0], a[1] + s * b[1], a[2] + s * b[2]};
}
double dot(const Vec &a, const Vec &b) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}
double endpoint(const Vec &r, const Vec &line, double ll) {
  Vec offset =
      add(r, -std::clamp(dot(r, line) / std::max(1e-24, ll), 0., 1.), line);
  return dot(offset, offset);
}
double distance2(const Vec &a, const Vec &b, const Vec &c, const Vec &d) {
  Vec u = sub(b, a), v = sub(d, c), r = sub(a, c);
  double uu = dot(u, u), vv = dot(v, v), uv = dot(u, v), ur = dot(u, r),
         vr = dot(v, r);
  double det = uu * vv - uv * uv;
  if (det > 1e-14 * uu * vv) {
    double s = (uv * vr - vv * ur) / det, t = (uu * vr - uv * ur) / det;
    if (s >= 0 && s <= 1 && t >= 0 && t <= 1) {
      Vec delta = add(add(r, s, u), -t, v);
      return dot(delta, delta);
    }
  }
  return std::min({endpoint(r, v, vv), endpoint(sub(b, c), v, vv),
                   endpoint(sub(c, a), u, uu), endpoint(sub(d, a), u, uu)});
}
struct Node {
  Vec lo, hi;
  int start, end, left = -1, right = -1;
};
struct Tree {
  std::vector<Vec> pts;
  std::vector<Node> nodes;
  Tree(const double *xyz, int n) {
    pts.reserve(n);
    for (int i = 0; i < n; ++i)
      pts.push_back({xyz[i * 3], xyz[i * 3 + 1], xyz[i * 3 + 2]});
    nodes.reserve(2 * n);
    build(0, n - 1);
  }
  int build(int a, int b) {
    int idx = nodes.size();
    nodes.push_back({pts[a], pts[a], a, b});
    if (b - a > 3) {
      int m = (a + b) / 2, l = build(a, m), r = build(m, b);
      Node &v = nodes[idx];
      v.left = l;
      v.right = r;
      for (int k = 0; k < 3; ++k) {
        v.lo[k] = std::min(nodes[l].lo[k], nodes[r].lo[k]);
        v.hi[k] = std::max(nodes[l].hi[k], nodes[r].hi[k]);
      }
    } else {
      auto &v = nodes[idx];
      for (int i = a + 1; i <= b; ++i)
        for (int k = 0; k < 3; ++k) {
          v.lo[k] = std::min(v.lo[k], pts[i][k]);
          v.hi[k] = std::max(v.hi[k], pts[i][k]);
        }
    }
    return idx;
  }
  void visit(int i, const Tree &other, int j, double &limit) const {
    const Node &a = nodes[i];
    const Node &b = other.nodes[j];
    double box = 0;
    for (int k = 0; k < 3; ++k) {
      double g = std::max({0., a.lo[k] - b.hi[k], b.lo[k] - a.hi[k]});
      box += g * g;
    }
    if (box >= limit)
      return;
    if (a.left < 0 && b.left < 0) {
      for (int x = a.start; x < a.end; ++x)
        for (int y = b.start; y < b.end; ++y)
          limit = std::min(limit, distance2(pts[x], pts[x + 1], other.pts[y],
                                            other.pts[y + 1]));
    } else if (b.left < 0 ||
               (a.left >= 0 && a.end - a.start >= b.end - b.start)) {
      visit(a.left, other, j, limit);
      visit(a.right, other, j, limit);
    } else {
      visit(i, other, b.left, limit);
      visit(i, other, b.right, limit);
    }
  }
};
} // namespace
extern "C" void pose_distances(int routes, int vertices, const double *xyz,
                               const int *group, double cap, double *result) {
  std::vector<Tree> trees;
  trees.reserve(routes);
  for (int i = 0; i < routes; ++i)
    trees.emplace_back(xyz + static_cast<size_t>(i) * vertices * 3, vertices);
  for (int i = 0; i < routes; ++i)
    for (int j = 0; j < i; ++j) {
      if (group[i] == group[j])
        continue;
      double lim = cap * cap;
      trees[i].visit(0, trees[j], 0, lim);
      result[i * routes + j] = result[j * routes + i] = std::sqrt(lim);
    }
}
