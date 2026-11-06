// Disposable AppContainer capability probe. No NewsRS or user data is used.
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <aclapi.h>
#include <userenv.h>
#include <cstdio>
#include <string>

static bool readable(const std::wstring& path) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    CloseHandle(h); return true;
}
static bool writable(const std::wstring& path) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    CloseHandle(h); DeleteFileW(path.c_str()); return true;
}
static bool connect_local(int port) {
    WSADATA data{}; if (WSAStartup(MAKEWORD(2,2), &data)) return false;
    SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (s == INVALID_SOCKET) { WSACleanup(); return false; }
    sockaddr_in address{}; address.sin_family = AF_INET; address.sin_port = htons(static_cast<u_short>(port));
    address.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    u_long nonblocking = 1;
    if (ioctlsocket(s, FIONBIO, &nonblocking) != 0) { closesocket(s); WSACleanup(); return false; }
    int result = connect(s, reinterpret_cast<sockaddr*>(&address), sizeof(address));
    bool ok = result == 0;
    if (!ok && WSAGetLastError() == WSAEWOULDBLOCK) {
        fd_set write_set; FD_ZERO(&write_set); FD_SET(s, &write_set);
        timeval timeout{2, 0};
        if (select(0, nullptr, &write_set, nullptr, &timeout) > 0) {
            int error = 0, size = sizeof(error);
            ok = getsockopt(s, SOL_SOCKET, SO_ERROR, reinterpret_cast<char*>(&error), &size) == 0 && error == 0;
        }
    }
    closesocket(s); WSACleanup(); return ok;
}
static bool grant_read_execute(const std::wstring& path, PSID sid) {
    PACL old_acl = nullptr, new_acl = nullptr; PSECURITY_DESCRIPTOR descriptor = nullptr;
    DWORD code = GetNamedSecurityInfoW(const_cast<LPWSTR>(path.c_str()), SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION, nullptr, nullptr, &old_acl, nullptr, &descriptor);
    if (code != ERROR_SUCCESS) return false;
    EXPLICIT_ACCESSW entry{}; entry.grfAccessPermissions = FILE_GENERIC_READ | FILE_GENERIC_EXECUTE;
    entry.grfAccessMode = GRANT_ACCESS; entry.grfInheritance = SUB_CONTAINERS_AND_OBJECTS_INHERIT;
    entry.Trustee.TrusteeForm = TRUSTEE_IS_SID; entry.Trustee.TrusteeType = TRUSTEE_IS_UNKNOWN;
    entry.Trustee.ptstrName = reinterpret_cast<LPWSTR>(sid);
    code = SetEntriesInAclW(1, &entry, old_acl, &new_acl);
    if (code == ERROR_SUCCESS) code = SetNamedSecurityInfoW(const_cast<LPWSTR>(path.c_str()), SE_FILE_OBJECT,
        DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION, nullptr, nullptr, new_acl, nullptr);
    if (new_acl) LocalFree(new_acl); if (descriptor) LocalFree(descriptor);
    return code == ERROR_SUCCESS;
}
int wmain(int argc, wchar_t** argv) {
    if (argc == 6 && std::wstring(argv[1]) == L"--child") {
        bool own_read = readable(argv[2]);
        bool secret_read = readable(argv[3]);
        bool own_write = writable(argv[4]);
        bool network = connect_local(_wtoi(argv[5]));
        int failures = (!own_read ? 1 : 0) | (secret_read ? 2 : 0) | (own_write ? 4 : 0) | (network ? 8 : 0);
        return failures ? 20 + failures : 0;
    }
    if (argc != 10) return 2;
    std::wstring executable = argv[1], folder = argv[2], secret = argv[3];
    int port = _wtoi(argv[4]);
    if (port < 1 || port > 65535 || !readable(executable) || !readable(secret) ||
        !writable(folder + L"\\parent-write-test") || !connect_local(port)) return 3;
    wchar_t name[80]; swprintf_s(name, L"NewsRS.VstProbe.%lu.%llu", GetCurrentProcessId(), GetTickCount64());
    PSID sid = nullptr;
    HRESULT hr = CreateAppContainerProfile(name, name, L"Disposable NewsRS test", nullptr, 0, &sid);
    if (FAILED(hr) || !sid) { std::fprintf(stderr, "profile_failed:%08lx\n", static_cast<unsigned long>(hr)); return 4; }
    int result = 5;
    if (grant_read_execute(folder, sid)) {
        SIZE_T size = 0; InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
        auto attributes = static_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(HeapAlloc(GetProcessHeap(), 0, size));
        if (attributes && InitializeProcThreadAttributeList(attributes, 1, 0, &size)) {
            SECURITY_CAPABILITIES capabilities{}; capabilities.AppContainerSid = sid;
            if (UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                         &capabilities, sizeof(capabilities), nullptr, nullptr)) {
                STARTUPINFOEXW startup{}; startup.StartupInfo.cb = sizeof(startup); startup.lpAttributeList = attributes;
                PROCESS_INFORMATION child{};
                std::wstring command = L"\"" + executable + L"\" --child \"" + executable + L"\" \"" + secret +
                    L"\" \"" + folder + L"\\child-write-test\" " + std::to_wstring(port);
                if (CreateProcessW(executable.c_str(), command.data(), nullptr, nullptr, FALSE,
                                   EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, nullptr, folder.c_str(),
                                   &startup.StartupInfo, &child)) {
                    DWORD wait = WaitForSingleObject(child.hProcess, 15000), exit_code = 99;
                    if (wait == WAIT_OBJECT_0 && GetExitCodeProcess(child.hProcess, &exit_code)) result = static_cast<int>(exit_code);
                    else { std::fprintf(stderr, "child_timeout_or_wait_failed:%lu\n", wait); TerminateProcess(child.hProcess, 1); WaitForSingleObject(child.hProcess, 5000); }
                    CloseHandle(child.hThread); CloseHandle(child.hProcess);
                } else std::fprintf(stderr, "create_failed:%lu\n", GetLastError());
                if (result == 0) {
                    SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
                    HANDLE output = CreateFileW(argv[7], GENERIC_WRITE, FILE_SHARE_READ, &sa, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
                    HANDLE null_handle = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &sa, OPEN_EXISTING, 0, nullptr);
                    HANDLE input = CreateFileW(argv[9], GENERIC_READ, FILE_SHARE_READ, &sa, OPEN_EXISTING, 0, nullptr);
                    result = 7;
                    if (output != INVALID_HANDLE_VALUE && null_handle != INVALID_HANDLE_VALUE && input != INVALID_HANDLE_VALUE) {
                        startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
                        startup.StartupInfo.hStdInput = input; startup.StartupInfo.hStdOutput = output; startup.StartupInfo.hStdError = null_handle;
                        std::wstring host_command = L"\"" + std::wstring(argv[5]) + L"\" \"" + argv[6] + L"\" \"" + argv[8] + L"\"";
                        PROCESS_INFORMATION host{};
                        if (CreateProcessW(argv[5], host_command.data(), nullptr, nullptr, TRUE,
                                           EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, nullptr, folder.c_str(),
                                           &startup.StartupInfo, &host)) {
                            std::fprintf(stderr, "host_pid:%lu\n", host.dwProcessId); std::fflush(stderr);
                            DWORD wait = WaitForSingleObject(host.hProcess, 15000), exit_code = 99;
                            if (wait == WAIT_OBJECT_0 && GetExitCodeProcess(host.hProcess, &exit_code)) {
                                result = exit_code == 0 ? 0 : 8;
                                if (exit_code != 0) std::fprintf(stderr, "host_exit:%lu\n", exit_code);
                            } else { std::fprintf(stderr, "host_timeout_or_wait_failed:%lu\n", wait); TerminateProcess(host.hProcess, 1); WaitForSingleObject(host.hProcess, 5000); }
                            CloseHandle(host.hThread); CloseHandle(host.hProcess);
                        } else std::fprintf(stderr, "host_create_failed:%lu\n", GetLastError());
                    }
                    if (output != INVALID_HANDLE_VALUE) CloseHandle(output);
                    if (null_handle != INVALID_HANDLE_VALUE) CloseHandle(null_handle);
                    if (input != INVALID_HANDLE_VALUE) CloseHandle(input);
                }
            }
            DeleteProcThreadAttributeList(attributes);
        }
        if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    }
    FreeSid(sid);
    HRESULT removed = DeleteAppContainerProfile(name);
    if (FAILED(removed)) { std::fprintf(stderr, "profile_cleanup_failed:%08lx\n", static_cast<unsigned long>(removed)); return 6; }
    std::fprintf(stderr, "profile_removed\n"); std::fflush(stderr);
    if (result == 0) std::puts("{\"appcontainer_file_network_negative_controls\":true,\"profile_removed\":true}");
    return result;
}
