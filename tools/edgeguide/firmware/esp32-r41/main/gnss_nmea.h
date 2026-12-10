#pragma once
#include <stdbool.h>
// Returns true for a checksummed RMC. A separate valid flag distinguishes void fixes.
bool eg_rmc(const char *line, bool *valid, double *lat, double *lon);
