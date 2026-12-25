import { getCapabilities, resetCapabilitiesCache } from "../../api/sessionApi";
import { IndexedDbSessionRepository } from "./indexedDbRepo";
import { RemoteSessionRepository } from "./remoteRepo";
import type { SessionRepository } from "./types";

export type {
  OptimisticRunInfo,
  PendingRecoveryResult,
  PendingRunRecord,
  SessionRepoChangeEvent,
  SessionRepository,
  StoredSessionRecord,
  StoredSessionSummary,
  SubmitPreparation
} from "./types";
export { renderSessionDetailMarkdown, triggerMarkdownDownload } from "./markdownExport";

let repoPromise: Promise<SessionRepository> | null = null;

export function resetSessionRepository(): void {
  repoPromise = null;
  resetCapabilitiesCache();
}

export function resolveSessionRepository(): Promise<SessionRepository> {
  if (!repoPromise) {
    repoPromise = getCapabilities()
      .then((capabilities) => {
        if (capabilities.session_storage === "client") {
          return new IndexedDbSessionRepository({
            legacyImportAvailable: Boolean(capabilities.legacy_import_available)
          });
        }
        const remoteMode = capabilities.session_storage === "supabase" ? "supabase" : "memory";
        return new RemoteSessionRepository(remoteMode);
      })
      .catch((error) => {
        repoPromise = null;
        throw error;
      });
  }
  return repoPromise;
}
