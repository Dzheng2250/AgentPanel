// WebSocket client with auto-reconnect
import type { Message } from '../types';

type WSMessageHandler = (msg: any) => void;

export class WSClient {
  private ws: WebSocket | null = null;
  private url: string;
  private handlers: Set<WSMessageHandler> = new Set();
  private retryDelay = 1000;
  private maxRetry = 30000;
  private shouldRun = false;

  constructor(url?: string) {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    this.url = url ?? `${protocol}//${window.location.host}/ws`;
  }

  start() {
    this.shouldRun = true;
    this.connect();
  }

  stop() {
    this.shouldRun = false;
    this.ws?.close();
    this.ws = null;
  }

  onMessage(handler: WSMessageHandler) {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  send(msg: any) {
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(msg));
    }
  }

  private connect() {
    if (!this.shouldRun) return;
    this.ws = new WebSocket(this.url);
    this.ws.onopen = () => {
      this.retryDelay = 1000;
      this.send({ type: 'subscribe_all' });
    };
    this.ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        for (const h of this.handlers) h(msg);
      } catch (e) {
        console.warn('WS parse error', e);
      }
    };
    this.ws.onclose = () => {
      if (!this.shouldRun) return;
      const delay = Math.min(this.maxRetry, this.retryDelay) + Math.random() * 500;
      this.retryDelay = Math.min(this.maxRetry, this.retryDelay * 2);
      setTimeout(() => this.connect(), delay);
    };
    this.ws.onerror = () => { /* let onclose handle */ };
  }
}

export const wsClient = new WSClient();