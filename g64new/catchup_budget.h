/* Diagnostic conversion of one shared reference-time budget to each rank's local cycles. */
#pragma once
#include <cstdint>
#include <cmath>
#include <string>
struct CatchupBudget {
    bool enabled=false;
    uint32_t referenceUs=0,localCycles=0;
    long double referenceEquivalentUs=0;
};
inline bool ConvertCatchupBudget(const std::string& token,uint64_t frequency,double rate,CatchupBudget& output) {
    CatchupBudget parsed;
    if(token=="unset") { output=parsed;return true; }
    if(token!="0" && token!="100" && token!="200" && token!="400") return false;
    parsed.enabled=true;parsed.referenceUs=static_cast<uint32_t>(std::stoul(token));
    if(parsed.referenceUs==0) { output=parsed;return true; }
    const long double factor=1.0L+static_cast<long double>(rate);
    if(!frequency || !std::isfinite(factor) || factor<=0) return false;
    const long double local=static_cast<long double>(parsed.referenceUs)*frequency/(1000000.0L*factor);
    if(!std::isfinite(local) || local<0) return false;
    const long double rounded=std::floor(local);
    if(rounded>16777214.0L) return false;
    // Round down: never allow more catch-up than the requested common budget.
    parsed.localCycles=static_cast<uint32_t>(rounded);
    parsed.referenceEquivalentUs=static_cast<long double>(parsed.localCycles)*factor*1000000.0L/frequency;
    output=parsed;return true;
}
