import { runSimulationLocal, type SimulateInput } from "./simulatorEngine";

self.onmessage = (event: MessageEvent<{ id: number; payload: SimulateInput }>) => {
  const { id, payload } = event.data;
  try {
    const result = runSimulationLocal(payload);
    self.postMessage({ id, ok: true, result });
  } catch (err) {
    self.postMessage({
      id,
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    });
  }
};
