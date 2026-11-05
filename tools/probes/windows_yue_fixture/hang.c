/* Test-only executable: spawn a child and report both PIDs, then wait. */
#include <windows.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    if (argc == 2 && strcmp(argv[1], "--child") == 0) {
        Sleep(120000);
        return 0;
    }
    const char *marker = NULL;
    for (int i = 1; i + 1 < argc; ++i) {
        if (strcmp(argv[i], "--out") == 0) marker = argv[i + 1];
    }
    if (!marker) return 2;
    char executable[MAX_PATH], command[MAX_PATH + 32];
    if (!GetModuleFileNameA(NULL, executable, MAX_PATH)) return 3;
    if (snprintf(command, sizeof(command), "\"%s\" --child", executable) < 0) return 4;
    STARTUPINFOA startup = {0}; PROCESS_INFORMATION process = {0};
    startup.cb = sizeof(startup);
    if (!CreateProcessA(executable, command, NULL, NULL, FALSE, CREATE_NO_WINDOW,
                        NULL, NULL, &startup, &process)) return 5;
    FILE *file = fopen(marker, "wb");
    if (!file) return 6;
    fprintf(file, "%lu %lu\n", (unsigned long)GetCurrentProcessId(), (unsigned long)process.dwProcessId);
    fclose(file);
    CloseHandle(process.hThread); CloseHandle(process.hProcess);
    Sleep(120000);
    return 0;
}
