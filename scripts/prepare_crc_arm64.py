from pathlib import Path

def replace(path, old, new):
    p = Path(path)
    s = p.read_text()
    if s.count(old) != 1:
        raise RuntimeError(f'Unexpected upstream source: {path}')
    p.write_text(s.replace(old, new))

replace('Makefile', 'LDLIBS += -Bstatic src/crc-ml/libs/libcrcml.a', 'LDLIBS += -Wl,-z,defs')
replace('src/Simulation.cpp', 'void Simulation::SetPropagationModel(PropagationModel propagationModel)\n{', 'void Simulation::SetPropagationModel(PropagationModel propagationModel)\n{\n\tif (propagationModel == CRC_MLPL || propagationModel == CRC_PATH_OBSCURA) {\n\t\tstd::fputs("CRC ML models disabled in this build\\n", stderr);\n\t\tstd::abort();\n\t}')
p = Path('src/Simulation.cpp'); p.write_text('#include <cstdio>\n#include <cstdlib>\n' + p.read_text())
replace('python-wrapper/crc_covlib/simulation.py', '        return self._lib.SetPropagationModel(self._sim_ptr, propagationModel.value)', '        if propagationModel in (PropagationModel.CRC_MLPL, PropagationModel.CRC_PATH_OBSCURA):\n            raise NotImplementedError("CRC ML models disabled in this build")\n        return self._lib.SetPropagationModel(self._sim_ptr, propagationModel.value)')
