// Independent diagnostic adapter over native ACL. No TileXR implementation is linked.
#include <acl/acl.h>
#include <cstddef>
#include <cstdint>
#include <dlfcn.h>

extern "C" int ep16_ipc_identity(int device, int32_t* pid, int64_t* sdid) {
    auto rc = aclrtDeviceGetBareTgid(pid);
    if (rc) return rc;
    return aclrtGetDeviceInfo(device, ACL_DEV_ATTR_SUPER_POD_DEVICE_ID, sdid);
}
extern "C" int ep16_ipc_export(void* buffer, size_t bytes, char* key, size_t capacity) {
    return aclrtIpcMemGetExportKey(buffer, bytes, key, capacity, ACL_RT_IPC_MEM_EXPORT_FLAG_DEFAULT);
}
extern "C" int ep16_ipc_allow(const char* key, uint32_t sdid, int32_t pid) {
    aclrtServerPid peer{sdid, &pid, 1};
    return aclrtIpcMemImportPidInterServer(key, &peer, 1);
}
extern "C" int ep16_ipc_import(const char* key, int multi_port, void** pointer) {
    if (multi_port) {
        auto rc = aclrtIpcMemSetAttr(key, ACL_RT_IPC_MEM_ATTR_ACCESS_LINK,
                                   ACL_RT_IPC_MEM_ATTR_ACCESS_LINK_UB_MULTI_PORT_PATH);
        if (rc) return rc;  // No silent fallback to the default path.
    }
    return aclrtIpcMemImportByKey(pointer, key, ACL_RT_IPC_MEM_IMPORT_FLAG_DEFAULT);
}
extern "C" int ep16_ipc_unmap(void* pointer) {
    using Close = int (*)(void*);
    auto close = reinterpret_cast<Close>(dlsym(RTLD_DEFAULT, "rtIpcCloseMemory"));
    return close ? close(pointer) : -1;
}
extern "C" int ep16_ipc_unexport(const char* key) { return aclrtIpcMemClose(key); }
