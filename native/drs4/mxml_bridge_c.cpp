// Windows (MSVC) only: C-linkage mxml functions for DRS.cpp. See mxml_bridge_cxx.cpp.

extern "C" {
#include "mxml.h"
}

namespace chattct_mxml {
PMXML_NODE parse_file(const char *f, char *err, int size, int *line);
PMXML_NODE find_node(PMXML_NODE tree, const char *path);
PMXML_NODE subnode(PMXML_NODE node, int idx);
char *get_value(PMXML_NODE node);
void free_tree(PMXML_NODE tree);
}  // namespace chattct_mxml

extern "C" {
PMXML_NODE mxml_parse_file(const char *f, char *err, int size, int *line) { return chattct_mxml::parse_file(f, err, size, line); }
PMXML_NODE mxml_find_node(PMXML_NODE tree, const char *path) { return chattct_mxml::find_node(tree, path); }
PMXML_NODE mxml_subnode(PMXML_NODE node, int idx) { return chattct_mxml::subnode(node, idx); }
char *mxml_get_value(PMXML_NODE node) { return chattct_mxml::get_value(node); }
void mxml_free_tree(PMXML_NODE tree) { chattct_mxml::free_tree(tree); }
}
