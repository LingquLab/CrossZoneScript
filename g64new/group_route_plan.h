/* Independent diagnostic configuration; no product changes. */
#pragma once
#include <array>
#include <cstdint>
#include <string>
struct GroupRoutePlan {
    bool explicitGroups=false;
    std::array<int,4> primary{{768,768,768,768}};
    static bool parse(const std::string& token, GroupRoutePlan& output) {
        GroupRoutePlan parsed;
        if(token=="unset") { output=parsed; return true; }
        parsed.explicitGroups=true;
        size_t pos=0;
        for(int group=0;group<4;++group) {
            int weight=0;size_t begin=pos;
            while(pos<token.size() && token[pos]>='0' && token[pos]<='9') {
                weight=weight*10+(token[pos++]-'0');
                if(weight>=1024) return false;
            }
            if(pos==begin || weight<1) return false;
            parsed.primary[group]=weight;
            if(group<3 && (pos==token.size() || token[pos++]!=':')) return false;
        }
        if(pos!=token.size()) return false;
        output=parsed; return true;
    }
    std::string joined(char separator) const {
        std::string result;
        for(int group=0;group<4;++group) {
            if(group) result+=separator;
            result+=std::to_string(primary[group]);
        }
        return result;
    }
    std::string token() const { return explicitGroups?joined(':'):"unset"; }
    uint64_t crossPrimaryBytes() const {
        constexpr int peers[4]={9,16,16,15};uint64_t units=0;
        for(int group=0;group<4;++group) units+=uint64_t(peers[group])*primary[group];
        return units*16384ULL;
    }
};
