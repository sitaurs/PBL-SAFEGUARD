#pragma once
#ifdef TEST_CAMERA_DIAG
#include <stdint.h>
void diagBegin();
void diagApplyBootDrive();
void diagLoop();
void diagStream(bool active);
void diagStage(unsigned stage);
void diagCapture(uint32_t us, bool ok);
void diagSend(uint32_t us, bool ok);
bool diagnosticCameraEnable(bool enabled);
#endif
