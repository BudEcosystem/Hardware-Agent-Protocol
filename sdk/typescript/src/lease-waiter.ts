import { BhmsError } from "./errors.js";

/** Keep a woken request visible to stop until acquire() actually resumes. */
export class LeaseWaiter {
  private interrupted = false;
  private resume?: () => void;

  constructor(readonly seq: number, readonly priority: number, readonly principal: string, readonly resources: string[]) {}

  get pending(): boolean { return !this.interrupted; }

  wake(): void { this.resume?.(); }

  interrupt(): void {
    this.interrupted = true;
    this.wake();
  }

  check(): void {
    if (this.interrupted) {
      throw new BhmsError("FENCED", "lease acquisition interrupted before grant", {
        field: "resources", hint: "check the equipment and permissions before acquiring a new lease",
      });
    }
  }

  wait(remaining: number, signal?: AbortSignal, unref = false): Promise<void> {
    return new Promise<void>((resolve) => {
      const done = () => {
        clearTimeout(timer);
        signal?.removeEventListener("abort", done);
        this.resume = undefined;
        resolve();
      };
      const timer = setTimeout(done, remaining);
      if (unref) timer.unref();
      this.resume = done;
      signal?.addEventListener("abort", done, { once: true });
    });
  }
}
