#!/bin/sh
set -eu
cd "$(dirname "$0")"
case "$(uname -s)" in Darwin) flags=-dynamiclib;; *) flags=-shared;; esac
${CXX:-c++} -std=c++17 -O2 -fPIC "$flags" bridge.cpp ITURP_1812.cpp ITURP_452_1812_common.cpp ITURP_2001.cpp ITURP_DigitalMaps.cpp -o libmeshcore_p1812.so
