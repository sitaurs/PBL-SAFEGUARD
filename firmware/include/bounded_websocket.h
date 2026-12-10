#pragma once

#include <WebSocketsClient.h>
#include <lwip/sockets.h>
#include <errno.h>

// NetworkClient::write retries after every partial write and can hold the
// camera loop for tens of seconds. Bound the whole plain-TCP write, not each
// retry. A partial WebSocket frame must close its connection before reuse.
class BoundedWebSocketsClient : public WebSocketsClient {
 public:
  uint32_t writeTimeouts = 0;
  static constexpr uint32_t WRITE_DEADLINE_MS = 3000;

 protected:
  size_t write(WSclient_t *client, uint8_t *out, size_t size) override {
    if (!client || !client->tcp || !out) return 0;
    // Secure clients must keep their TLS record layer.
    if (client->isSSL) return WebSockets::write(client, out, size);
    int socket = client->tcp->fd();
    if (socket < 0) return 0;
    uint32_t started = millis();
    size_t sent = 0;
    while (sent < size) {
      if ((uint32_t)(millis() - started) >= WRITE_DEADLINE_MS) {
        writeTimeouts++;
        break;
      }
      int count = ::send(socket, out + sent, size - sent, MSG_DONTWAIT);
      if (count > 0) {
        sent += count;
      } else if (count == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
        break;
      } else {
        delay(1);
      }
    }
    if (sent != size) client->tcp->stop();
    return sent;
  }
};
