#pragma once

#include <hcomm/hcomm_res.h>

// Declaration copied from CANN hcomm v9.2.0, commit
// 95dd5a3f4dd78d05b32fa7a679b8d16f5b3f2cea:
// src/base_comm/primitives/api_c_adpt/hcomm_channel_c_adpt.cc.
// The selected real libhcomm.so must export this C API. No implementation is supplied here.
extern "C" HcommResult HcommChannelGetRemoteMems(
    ChannelHandle channelHandle, uint32_t* memNum, CommMem** remoteMem, char*** memInfos);
