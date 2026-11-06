// Disposable fault fixture; it is never distributed with the application.
#include <windows.h>
#include <cstdio>
#include <string>

int wmain(int argc, wchar_t** argv) {
    if (argc == 2 && std::wstring(argv[1]) == L"--child") { Sleep(INFINITE); return 0; }
    if (argc != 3) return 2;
    wchar_t self[MAX_PATH];
    if (!GetModuleFileNameW(nullptr, self, MAX_PATH)) return 3;
    std::wstring command = L"\"" + std::wstring(self) + L"\" --child";
    STARTUPINFOW startup{}; startup.cb = sizeof(startup);
    PROCESS_INFORMATION child{};
    if (!CreateProcessW(nullptr, command.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW,
                        nullptr, nullptr, &startup, &child)) return 4;
    auto marker = std::wstring(argv[1]) + L".ids";
    FILE* file = _wfopen(marker.c_str(), L"w");
    if (!file) return 5;
    std::fprintf(file, "%lu %lu\n", GetCurrentProcessId(), child.dwProcessId);
    std::fclose(file);
    CloseHandle(child.hThread); CloseHandle(child.hProcess);
    if (std::wstring(argv[1]).find(L"overflow") != std::wstring::npos) {
        std::string chunk(65536, 'x');
        for (int i = 0; i < 64; ++i) { std::fwrite(chunk.data(), 1, chunk.size(), stdout); std::fflush(stdout); }
    }
    Sleep(INFINITE);
    return 0;
}
