import type { AccessLensClient } from "../types";
import { HttpAccessLensClient } from "./client";

export interface ClientConfiguration {
  readonly client: AccessLensClient;
  readonly adapterMode: "api" | "fixtures";
}

export async function createClientConfiguration(): Promise<ClientConfiguration> {
  if (import.meta.env.VITE_ACCESSLENS_DATA_MODE === "fixtures") {
    const { createDevFixtureClient } = await import("./devFixtureClient");
    return { client: createDevFixtureClient(), adapterMode: "fixtures" };
  }

  return {
    client: new HttpAccessLensClient(import.meta.env.VITE_API_BASE_URL ?? ""),
    adapterMode: "api",
  };
}
