// Pure inverse math shared by the independent Host diagnostic and offline checks.
#pragma once
#include <cmath>
#include <cstdint>
template<class Model>
bool PhaseLocalBase(const Model& model,int64_t target,uint64_t& base) {
    const long double slope=1.0L+model.rateCorrection;
    if(target<=0 || !model.cyclesPerSecond || !std::isfinite(slope) || slope<=0 ||
       !std::isfinite(model.offsetCycles)) return false;
    const long double local=std::ceil(static_cast<long double>(model.anchorCycle)+
        (static_cast<long double>(target)-model.anchorCycle-model.offsetCycles)/slope);
    if(!std::isfinite(local) || local<=0 || local>static_cast<long double>(INT64_MAX)) return false;
    base=static_cast<uint64_t>(local);return true;
}
