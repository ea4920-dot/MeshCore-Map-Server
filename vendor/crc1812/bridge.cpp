#include "ITURP_1812.h"
#include <cmath>
extern "C" double meshcore_p1812(double f, double a, double b, double c, double e, double ht, double hr, unsigned n, double* d, double* h) noexcept {
 try { ITURP_1812 model; return model.BasicTransmissionloss(f,50,50,a,b,c,e,ht,hr,true,n,d,h,nullptr,nullptr,nullptr,nullptr,500,500,40,320); } catch (...) { return NAN; }
}
