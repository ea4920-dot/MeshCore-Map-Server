#include "crc-ml/include/crc-ml.h"
#include <cstdio>
#include <cstdlib>
namespace {
[[noreturn]] void unavailable() { std::fputs("CRC ML models disabled in this build\n", stderr); std::abort(); }
struct ML final : IMLPLModel { void Release() override { delete this; } float ExcessLoss(float,float,float) override { unavailable(); } };
struct PO final : IPathObscuraModel { void Release() override { delete this; } const char* Version() override { return "disabled"; } float PathLoss(float,float,float,float,int,float,int) override { unavailable(); } };
}
IMLPLModel* NewMLPLModel() { return new ML; }
IPathObscuraModel* NewPathObscuraModel() { return new PO; }
