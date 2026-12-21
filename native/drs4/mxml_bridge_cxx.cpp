// Windows (MSVC) only. PSI's DRS.cpp includes mxml.h inside extern "C" when
// built with MSVC, but mxml itself is C++ (mxml.cxx uses <string>). These two
// files bridge the gap: this one calls the C++ mxml functions, and
// mxml_bridge_c.cpp exports them under the C names DRS.cpp links against.

#include "mxml.h"

namespace chattct_mxml {
PMXML_NODE parse_file(const char *f, char *err, int size, int *line) { return mxml_parse_file(f, err, size, line); }
PMXML_NODE find_node(PMXML_NODE tree, const char *path) { return mxml_find_node(tree, path); }
PMXML_NODE subnode(PMXML_NODE node, int idx) { return mxml_subnode(node, idx); }
char *get_value(PMXML_NODE node) { return mxml_get_value(node); }
void free_tree(PMXML_NODE tree) { mxml_free_tree(tree); }
}  // namespace chattct_mxml
