#include "tilexr/moonep/combine_ht.h"

#include <cstdio>

int main()
{
    TileXRCombineHTConfig config{0, 64, 5, 7168, 1, 64, 96, 3, 1, 8, 40,
        TILEXR_COMBINE_HT_SEND_REDUCE, 0};
    TileXRCombineHTLayout layout{};
    if (TileXRMoonEpCombineHTGetLayout(&config, &layout) != 0) {
        return 1;
    }
    std::printf("%u %u\n", layout.reserved, layout.groups);
}
