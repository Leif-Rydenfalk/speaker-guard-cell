# speaker-guard-cell

cell:speaker.guard@0.1.0 — thin membrane cell (HealthOp / Check / Audit ops) over the parity-gated
Rust reference binary from repo:speaker-guard. Enforces "know WHO said each line before you act":
a line's speaker is taken only from the channel's own structured field; unknown => verdict `unknown`,
fail closed (no draft, no act). Default-deny door, path-contained inputs, ground truth verified
through the shipped instance.

Reference: https://github.com/Leif-Rydenfalk/speaker-guard
