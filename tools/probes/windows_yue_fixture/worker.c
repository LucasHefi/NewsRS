/* Synthetic engine for queue coordination tests, never a music model. */
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char **argv) {
    const char *request = NULL, *output = NULL;
    for (int i = 1; i + 1 < argc; ++i) {
        if (strcmp(argv[i], "--request") == 0) request = argv[i + 1];
        if (strcmp(argv[i], "--out") == 0) output = argv[i + 1];
    }
    if (!request || !output) return 2;
    FILE *input = fopen(request, "rb");
    if (!input) return 3;
    char content[65537]; size_t n = fread(content, 1, sizeof(content) - 1, input);
    fclose(input); content[n] = 0;
    if (strstr(content, "fixture-hang")) {
        FILE *marker = fopen(output, "wb");
        if (!marker) return 6;
        fprintf(marker, "running %lu", (unsigned long)GetCurrentProcessId()); fclose(marker);
        if (strstr(content, "fixture-progress")) {
            fprintf(stderr, "[NAR] Step 1/4, 1 ms\n[NAR] Step 2/4, 1 ms\n[NAR] Step 1/4, old\n");
            fflush(stderr);
        }
        Sleep(120000); return 0;
    }
    if (strstr(content, "fixture-fail")) return 7;
    FILE *file = fopen(output, "wb");
    if (!file) return 4;
    if (strstr(content, "fixture-invalid")) {
        fwrite("broken", 1, 6, file); fclose(file); return 0;
    }
    if (!strstr(content, "fixture-success")) { fclose(file); return 5; }
    const uint32_t frames = 48000, bytes = frames * 4, riff = 36 + bytes;
    const uint32_t fmt_size = 16, rate = 48000, byte_rate = 192000;
    const uint16_t pcm = 1, channels = 2, align = 4, bits = 16;
    fwrite("RIFF", 1, 4, file); fwrite(&riff, 4, 1, file); fwrite("WAVEfmt ", 1, 8, file);
    fwrite(&fmt_size, 4, 1, file); fwrite(&pcm, 2, 1, file); fwrite(&channels, 2, 1, file);
    fwrite(&rate, 4, 1, file); fwrite(&byte_rate, 4, 1, file); fwrite(&align, 2, 1, file);
    fwrite(&bits, 2, 1, file); fwrite("data", 1, 4, file); fwrite(&bytes, 4, 1, file);
    for (uint32_t i = 0; i < frames; ++i) { int16_t sample[2] = {100, -100}; fwrite(sample, 2, 2, file); }
    return fclose(file) == 0 ? 0 : 6;
}
