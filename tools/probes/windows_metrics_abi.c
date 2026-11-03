/* Compile against a Windows SDK to cross-check the x64 ctypes declarations.
 * Example: x86_64-w64-mingw32-gcc -c tools/probes/windows_metrics_abi.c -o /tmp/newsrs-metrics-abi.o
 * This checks layout only; a running Windows system is needed for API tests.
 */
#include <winsock2.h>
#include <windows.h>
#include <netioapi.h>
#include <stddef.h>

_Static_assert(sizeof(MEMORYSTATUSEX) == 64, "MEMORYSTATUSEX size");
_Static_assert(sizeof(MIB_IF_ROW2) == 1352, "MIB_IF_ROW2 size");
_Static_assert(offsetof(MIB_IF_TABLE2, Table) == 8, "MIB_IF_TABLE2 rows");
_Static_assert(offsetof(MIB_IF_ROW2, InterfaceIndex) == 8, "InterfaceIndex");
_Static_assert(offsetof(MIB_IF_ROW2, Alias) == 28, "Alias");
_Static_assert(offsetof(MIB_IF_ROW2, Type) == 1128, "Type");
_Static_assert(offsetof(MIB_IF_ROW2, NetworkGuid) == 1168, "NetworkGuid");
_Static_assert(offsetof(MIB_IF_ROW2, InOctets) == 1208, "InOctets");
_Static_assert(offsetof(MIB_IF_ROW2, OutOctets) == 1280, "OutOctets");
