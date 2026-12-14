// Inspect the actual lwIP allocation on its own TCP/IP thread, not an app macro.
#include <lwip/tcp.h>
#include <lwip/priv/tcpip_priv.h>

struct Probe {
  tcpip_api_call_data call;
  unsigned bytes;
};

static err_t inspect(tcpip_api_call_data *base) {
  Probe *p = reinterpret_cast<Probe *>(base);
  tcp_pcb *pcb = tcp_new();
  if (!pcb) return ERR_MEM;
  p->bytes = tcp_sndbuf(pcb);
  tcp_abort(pcb);
  return ERR_OK;
}

unsigned actualTcpSendBuffer() {
  Probe p = {};
  return tcpip_api_call(inspect, &p.call) == ERR_OK ? p.bytes : 0;
}
