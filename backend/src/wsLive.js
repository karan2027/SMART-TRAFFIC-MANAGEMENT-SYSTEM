const { WebSocketServer } = require('ws');
const { isTokenAuthorized } = require('./middleware/streamSecurity');
const { collectLiveOverview } = require('./controllers/streamController');

function attachLiveWebSocket(httpServer) {
  const wss = new WebSocketServer({ noServer: true });

  httpServer.on('upgrade', (req, socket, head) => {
    const pathname = (req.url || '').split('?')[0];
    if (pathname !== '/ws/live') {
      socket.destroy();
      return;
    }

    if (!isTokenAuthorized(req)) {
      socket.write('HTTP/1.1 401 Unauthorized\r\nConnection: close\r\n\r\n');
      socket.destroy();
      return;
    }

    wss.handleUpgrade(req, socket, head, (ws) => {
      wss.emit('connection', ws, req);
    });
  });

  wss.on('connection', async (ws) => {
    let closed = false;
    ws.on('close', () => {
      closed = true;
    });

    try {
      const initial = await collectLiveOverview();
      if (!closed && ws.readyState === 1) {
        ws.send(JSON.stringify({ type: 'SNAPSHOT', data: initial }));
      }
    } catch (e) {}

    const timer = setInterval(async () => {
      if (closed || ws.readyState !== 1) {
        clearInterval(timer);
        return;
      }
      try {
        const snapshot = await collectLiveOverview();
        if (!closed && ws.readyState === 1) {
          ws.send(JSON.stringify({ type: 'TICK', data: snapshot }));
        }
      } catch (e) {}
    }, 1000);

    ws.on('close', () => clearInterval(timer));
  });

  return wss;
}

module.exports = { attachLiveWebSocket };
