// Loaded with --import ahead of the built server, it sends the server process its own SIGNAL_SELF from inside one
// start-up step, so the signal lands at the same point every run instead of wherever a loaded machine puts it:
//   SIGNAL_AT=announce  right after the "listening" line is written, before anything else runs
//   SIGNAL_AT=listen    as the server starts to listen, after the data directory is open
// A process with no handler installed by then takes the signal's default action and dies by it. As the process exits,
// the preload writes "signal-self: database closed" to stderr if the server closed its metadata database first, so a
// row can tell a server that closed what it opened from one that only exited.
import { writeSync } from "node:fs";
import { Server } from "node:net";
import { DatabaseSync } from "node:sqlite";

const signal = process.env.SIGNAL_SELF;
const at = process.env.SIGNAL_AT;

if (signal && at === "announce") {
  const write = process.stdout.write;
  process.stdout.write = function (chunk, ...rest) {
    const written = write.call(this, chunk, ...rest);
    if (String(chunk).includes("listening on")) process.kill(process.pid, signal);
    return written;
  };
} else if (signal && at === "listen") {
  const listen = Server.prototype.listen;
  Server.prototype.listen = function (...args) {
    process.kill(process.pid, signal);
    return listen.apply(this, args);
  };
}

if (signal) {
  let closed = false;
  const close = DatabaseSync.prototype.close;
  DatabaseSync.prototype.close = function (...args) {
    const result = close.apply(this, args);
    closed = true;
    return result;
  };
  process.once("exit", () => { if (closed) writeSync(2, "signal-self: database closed\n"); });
}
