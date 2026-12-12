import { onMounted, onUnmounted } from "vue";

/** Mengelola koneksi SSE dashboard ke backend. */
export function useLiveStream(onMessage) {
  let source = null;

  const connect = () => {
    source = new EventSource("/api/v1/stream");

    source.onmessage = (event) => {
      const tSse = Date.now(); // waktu SSE tiba, dicatat SEBELUM parse (untuk pengukuran latensi di stores/latencyProbe.js)
      try {
        onMessage(JSON.parse(event.data), tSse);
      } catch (err) {
        console.error("Gagal parse event SSE:", err);
      }
    };

    source.onerror = () => {
      source?.close();
      setTimeout(connect, 2000);
    };
  };

  onMounted(connect);
  onUnmounted(() => source?.close());
}
