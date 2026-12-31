"use client";
import { useEffect, useState, useRef, FormEvent, PointerEvent } from "react";
const backend = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
type Source = {
  id: string;
  publication: string;
  edition: string;
  issued: string;
  status: string;
  count: number;
  error?: string;
};
type Box = {
  source: string;
  page: number;
  x: number;
  y: number;
  w: number;
  h: number;
};
type Story = {
  status: string;
  version: number;
  body: string;
  confidence: number | null;
  id: string;
  headline: string;
  category: string;
  regions: Box[];
};
async function api(
  path: string,
  body?: unknown,
  method = body ? "POST" : "GET",
) {
  const file = body instanceof File;
  const res = await fetch(backend + path, {
    method,
    headers: body
      ? { "Content-Type": file ? "application/pdf" : "application/json" }
      : {},
    body: file ? body : JSON.stringify(body),
  });
  if (!res.ok) {
    const { detail } = await res.json();
    throw Error(
      typeof detail === "string" ? detail : "Please check the upload details.",
    );
  }
  return res.json();
}
export default function Desk() {
  const [sources, setSources] = useState<Source[]>([]),
    [active, setActive] = useState(""),
    [adding, add] = useState(false),
    [error, report] = useState(""),
    [busy, setBusy] = useState(false);
  const current = sources.find((s) => s.id === active);
  async function reload() {
    setSources(await api("/sources"));
  }
  useEffect(() => {
    reload().catch(() => report("Start the API on port 8000."));
  }, []);
  useEffect(() => {
    if (
      !sources.some((s) =>
        ["queued", "scanning", "receiving"].includes(s.status),
      )
    )
      return;
    const id = setTimeout(
      () => reload().catch(() => report("API unavailable")),
      2000,
    );
    return () => clearTimeout(id);
  }, [sources]);
  async function run(action: () => Promise<void>) {
    report("");
    setBusy(true);
    try {
      await action();
    } catch (e) {
      report((e as Error).message);
    } finally {
      setBusy(false);
      await reload().catch(() => report("API unavailable"));
    }
  }
  function upload(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget),
      files = form.getAll("files") as File[];
    run(async () => {
      if (
        files.length > 20 ||
        files.some(
          (f) =>
            !f.size ||
            f.size > 10000000 ||
            !f.name.toLowerCase().endsWith(".pdf"),
        )
      )
        throw Error("Choose 1–20 PDFs, up to 10 MB each.");
      const items = files.map((f) => ({
        filename: f.name,
        size: f.size,
        publication:
          files.length > 1
            ? f.name.slice(0, -4)
            : form.get("publication") || f.name.slice(0, -4),
        edition: form.get("edition"),
        issued: form.get("issued"),
      }));
      const rows = await api("/upload-batches", items);
      const failures = [];
      for (const [i, row] of rows.entries()) {
        try {
          await api("/uploads/" + row.id, files[i], "PUT");
        } catch {
          failures.push(files[i].name);
        }
      }
      add(false);
      if (failures.length) report("Upload failed for " + failures.join(", "));
    });
  }
  return (
    <>
      <header>
        <strong>◩ Folio</strong>
        <span>Newspaper desk</span>
        <button
          onClick={() => {
            setActive("");
            add(false);
          }}
        >
          All issues
        </button>
      </header>
      <main>
        {error && <p role="alert">{error}</p>}
        {current ? (
          <Editor
            key={active}
            source={current}
            back={() => setActive("")}
            decide={(action) =>
              run(async () => {
                await api("/sources/" + active + "/" + action, {});
                if (action !== "accept") setActive("");
              })
            }
          />
        ) : (
          <>
            <div className="row">
              <div>
                <small>WORKSPACE</small>
                <h1>Newspaper issues</h1>
              </div>
              <button onClick={() => add(!adding)}>
                {adding ? "Cancel" : "+ Upload PDFs"}
              </button>
            </div>
            {adding && (
              <form onSubmit={upload}>
                <h2>Upload newspapers</h2>
                <p>
                  Up to 20 PDFs, 10 MB each. For multiple files, each filename
                  becomes the publication name. Edition and date apply to the
                  batch.
                </p>
                <label>
                  Files
                  <input
                    required
                    type="file"
                    multiple
                    accept=".pdf"
                    name="files"
                  />
                </label>
                <label>
                  Publication (single file)
                  <input
                    name="publication"
                    placeholder="Defaults to filename"
                  />
                </label>
                <label>
                  Edition
                  <input name="edition" required />
                </label>
                <label>
                  Issue date
                  <input type="date" required name="issued" />
                </label>
                <button disabled={busy}>Upload for checking</button>
              </form>
            )}
            {!sources.length && !adding && (
              <article>
                <small>GET STARTED</small>
                <h2>Review your first issue</h2>
                <p>
                  The backend detects stories, reads the text and prepares
                  clippings for your approval.
                </p>
                <button
                  disabled={busy}
                  onClick={() =>
                    run(async () => setActive((await api("/sample", {})).id))
                  }
                >
                  Open sample issue →
                </button>
              </article>
            )}
            {sources.map((s) => (
              <section key={s.id} className="row">
                <div>
                  <small>
                    {s.issued} · {s.edition}
                  </small>
                  <h2>{s.publication}</h2>
                  {s.error && <p>{s.error}</p>}
                </div>
                <span>
                  {s.status} · {s.count} pages
                </span>
                {["ready", "review"].includes(s.status) && (
                  <button onClick={() => setActive(s.id)}>
                    {s.status === "ready" ? "Review clippings" : "Verify issue"}
                  </button>
                )}
                {s.status === "blocked" && (
                  <button
                    disabled={busy}
                    onClick={() =>
                      run(async () => {
                        await api("/sources/" + s.id + "/retry", {});
                      })
                    }
                  >
                    Retry
                  </button>
                )}
              </section>
            ))}
          </>
        )}
      </main>
    </>
  );
}

function Editor({
  source: s,
  back,
  decide,
}: {
  source: Source;
  back: () => void;
  decide: (action: string) => void;
}) {
  const [page, go] = useState(1),
    [boxes, set] = useState<Box[]>([]),
    [start, anchor] = useState<number[]>(),
    [drag, draw] = useState<Box>(),
    [title, name] = useState(""),
    [category, select] = useState("Uncategorized"),
    [text, edit] = useState(""),
    [selected, pick] = useState<Story>(),
    [merges, merge] = useState<string[]>([]),
    [tab, filter] = useState("pending"),
    [processing, progress] = useState<Record<string, string>>({}),
    [saving, busy] = useState(false),
    [refresh, update] = useState(0),
    [manual, create] = useState(false),
    [stories, list] = useState<Story[]>([]),
    [msg, say] = useState("");
  const path = "/sources/" + s.id + "/pages/",
    storyPath = "/stories/" + s.id,
    ready = s.status === "ready";
  const locked = !!selected && selected.status !== "pending";
  const candidates = stories.filter((st) => st.status === tab);
  const failed = Object.keys(processing).filter(
    (k) => processing[k] === "failed",
  );
  const empty = Object.keys(processing).filter(
    (k) => processing[k] === "empty",
  );
  const done = Object.values(processing).filter((v) =>
    ["done", "empty", "failed"].includes(v),
  ).length;
  function load(st?: Story) {
    pick(st);
    merge([]);
    create(!st);
    set(st?.regions || []);
    name(st?.headline || "");
    edit(st?.body || "");
    select(st?.category || "Uncategorized");
    say("");
    if (st) go(st.regions[0].page);
  }
  useEffect(() => {
    if (!ready) return;
    let stop = false,
      timer: ReturnType<typeof setTimeout>;
    const url = "/extraction/" + s.id;
    async function poll(initial = false) {
      try {
        const states = await api(url);
        if (stop) return;
        if (initial && Object.keys(states).length === 0) await api(url, {});
        const next = await api(storyPath);
        if (stop) return;
        progress(states);
        list(next);
        if (
          Object.values(states).filter((x) =>
            ["done", "empty", "failed"].includes(String(x)),
          ).length < s.count
        )
          timer = setTimeout(() => poll(), 2200);
      } catch {
        if (!stop)
          say("Could not load the review queue. Reopen this issue to retry.");
      }
    }
    poll(true);
    return () => {
      stop = true;
      clearTimeout(timer);
    };
  }, [ready, s.id, s.count, storyPath, refresh]);
  useEffect(() => {
    if (!selected && !manual && candidates.length) load(candidates[0]);
  }, [stories, tab, selected, manual]);
  function resize(
    i: number,
    field: keyof Pick<Box, "x" | "y" | "w" | "h">,
    value: number,
  ) {
    const b = { ...boxes[i], [field]: value / 100 };
    b.x = Math.max(0, Math.min(0.995, b.x));
    b.y = Math.max(0, Math.min(0.995, b.y));
    b.w = Math.max(0.005, Math.min(1 - b.x, b.w));
    b.h = Math.max(0.005, Math.min(1 - b.y, b.h));
    set(boxes.map((box, j) => (i === j ? b : box)));
  }
  function point(e: PointerEvent<HTMLDivElement>) {
    const r = e.currentTarget.getBoundingClientRect(),
      limit = (n: number) => Math.min(1, Math.max(0, n));
    return [
      limit((e.clientX - r.left) / r.width),
      limit((e.clientY - r.top) / r.height),
    ];
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    if (!start) return;
    const [a, b] = start,
      [x, y] = point(e);
    const box = {
      source: s.id,
      page,
      x: Math.min(a, x),
      y: Math.min(b, y),
      w: Math.abs(a - x),
      h: Math.abs(b - y),
    };
    if (e.type === "pointerup") {
      if (box.w > 0.005 && box.h > 0.005) set([...boxes, box]);
      anchor(undefined);
      draw(undefined);
    } else draw(box);
  }
  async function save(action: string, splitAt?: number) {
    busy(true);
    try {
      const draft = {
        headline: title,
        category,
        body: text,
        regions: boxes,
        merge: merges,
        version: selected?.version,
      };
      if (selected) {
        if (splitAt !== undefined) {
          const box = boxes[splitAt];
          const first = { ...box, h: box.h / 2 },
            second = { ...box, y: box.y + box.h / 2, h: box.h / 2 };
          draft.regions = boxes.map((r, i) => (i === splitAt ? first : r));
          await api("/review/" + s.id + "/" + selected.id + "/save", {
            ...draft,
            split: {
              headline: "Split · " + title.slice(0, 150),
              category,
              body: "",
              regions: [second],
            },
          });
        } else
          await api(
            "/review/" + s.id + "/" + selected.id + "/" + action,
            draft,
          );
      } else await api(storyPath, draft);
      const next: Story[] = await api(storyPath);
      list(next);
      filter("pending");
      const id = action === "save" ? selected?.id : undefined;
      const target =
        next.find((st) => st.id === id) ||
        next.find((st) => st.status === "pending");
      load(target);
      create(false);
      say(
        splitAt !== undefined
          ? "Split into two pending stories. Check both texts."
          : action === "save"
            ? "Changes saved"
            : action === "approve"
              ? "Clipping approved"
              : "Clipping rejected",
      );
    } catch (e) {
      say((e as Error).message);
    } finally {
      busy(false);
    }
  }
  return (
    <>
      <div className="row">
        <div>
          <small>
            {s.edition} · {s.issued}
          </small>
          <h1>{s.publication}</h1>
        </div>
        <button onClick={back}>Close</button>
      </div>
      {ready && (
        <section className="queue">
          <div className="row">
            <strong>Review desk</strong>
            <span>
              {done < s.count ? "Finding stories" : "Analysis finished"} ·{" "}
              {done}/{s.count} pages
            </span>
            {["pending", "approved", "rejected"].map((t) => (
              <button
                key={t}
                className={tab === t ? "" : "muted"}
                onClick={() => {
                  filter(t);
                  pick(undefined);
                  create(false);
                  set([]);
                  say("");
                }}
              >
                {t} ({stories.filter((st) => st.status === t).length})
              </button>
            ))}
            <button
              onClick={() => {
                filter("pending");
                load();
              }}
            >
              + Add missed story
            </button>
          </div>
          {failed.length > 0 && (
            <p>
              Analysis failed on pages {failed.join(", ")}.{" "}
              <button
                onClick={async () => {
                  await api("/extraction/" + s.id, {});
                  progress({});
                  setTimeout(() => update(refresh + 1), 600);
                }}
              >
                Retry
              </button>
            </p>
          )}
          {empty.length > 0 && (
            <p>
              No readable text on pages {empty.join(", ")}. Inspect them
              manually.
            </p>
          )}
          <div className="cards">
            {candidates.map((st) => (
              <button
                key={st.id}
                disabled={saving}
                className={selected?.id === st.id ? "chosen" : ""}
                onClick={() => load(st)}
              >
                <img
                  loading="lazy"
                  src={backend + "/crop/" + st.id + "/0?v=" + st.version}
                  alt=""
                />
                <span>
                  <small>
                    P{st.regions[0].page} · {st.category}
                  </small>
                  {st.headline}
                </span>
              </button>
            ))}
          </div>
          {!candidates.length && (
            <p>
              {done < s.count
                ? "Waiting for detected stories…"
                : "No " + tab + " stories."}
            </p>
          )}
        </section>
      )}
      <div className="editor">
        <nav>
          {Array.from({ length: s.count }, (_, i) => (
            <button
              className={i + 1 === page ? "active" : ""}
              key={i}
              onClick={() => go(i + 1)}
            >
              <img src={backend + path + (i + 1) + "?thumb=true"} alt="" />
              Page {i + 1}
            </button>
          ))}
        </nav>
        <div
          className="paper"
          onPointerDown={(e) => {
            if (ready && !locked && (manual || selected)) {
              e.currentTarget.setPointerCapture(e.pointerId);
              anchor(point(e));
              say("");
            }
          }}
          onPointerMove={move}
          onPointerUp={move}
          onPointerCancel={() => {
            draw(undefined);
            anchor(undefined);
          }}
        >
          <img
            key={page}
            draggable={false}
            src={backend + path + page}
            alt={"Page " + page}
          />
          {(drag ? [...boxes, drag] : boxes).map(
            (r, i) =>
              r.page === page && (
                <b
                  key={i}
                  style={{
                    left: r.x * 100 + "%",
                    top: r.y * 100 + "%",
                    width: r.w * 100 + "%",
                    height: r.h * 100 + "%",
                  }}
                >
                  {i + 1}
                </b>
              ),
          )}
        </div>
        <aside>
          {ready ? (
            <>
              <div role="status">{msg}</div>
              {!manual && !selected ? (
                <p>Select a clipping above or add a missed story.</p>
              ) : (
                <>
                  <small>
                    {manual
                      ? "MANUAL CLIPPING"
                      : selected?.status.toUpperCase()}{" "}
                    {selected?.confidence != null &&
                      " · OCR " + Math.round(selected.confidence * 100) + "%"}
                  </small>
                  <h2>
                    {locked
                      ? "Story details"
                      : manual
                        ? "New story"
                        : "Check clipping"}
                  </h2>
                  {!locked && (
                    <p>
                      Draw additional regions on any page. Adjust bounds below.
                      Check the text after changing the crop.
                    </p>
                  )}
                  <fieldset disabled={locked || saving}>
                    <label>
                      Headline
                      <input
                        value={title}
                        onChange={(e) => name(e.target.value)}
                      />
                    </label>
                    <label>
                      Category
                      <select
                        value={category}
                        onChange={(e) => select(e.target.value)}
                      >
                        {[
                          "Uncategorized",
                          "Advertisement",
                          "Agriculture",
                          "Accident",
                          "Crime",
                          "Politics",
                          "Education",
                          "Health",
                          "Environment",
                          "Business",
                          "Sports",
                          "Infrastructure",
                        ].map((c) => (
                          <option key={c}>{c}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Extracted text
                      <textarea
                        rows={6}
                        value={text}
                        onChange={(e) => edit(e.target.value)}
                      />
                    </label>
                    {!locked && (
                      <div className="actions">
                        <button
                          disabled={!title.trim() || !boxes.length}
                          onClick={() => save("save")}
                        >
                          Save changes
                        </button>
                        {selected && (
                          <>
                            <button
                              disabled={
                                !title.trim() ||
                                !boxes.length ||
                                !!merges.length ||
                                ["Uncategorized", "Advertisement"].includes(
                                  category,
                                )
                              }
                              onClick={() => save("approve")}
                            >
                              Approve
                            </button>
                            <button
                              className="muted"
                              disabled={
                                !!merges.length ||
                                !title.trim() ||
                                !boxes.length
                              }
                              onClick={() => save("reject")}
                            >
                              Reject
                            </button>
                          </>
                        )}
                      </div>
                    )}
                    {!locked && selected && (
                      <label>
                        Join another story
                        <select
                          value=""
                          onChange={(e) => {
                            const item = stories.find(
                              (st) => st.id === e.target.value,
                            );
                            if (!item) return;
                            set([...boxes, ...item.regions]);
                            edit([text, item.headline, item.body].join("\n"));
                            merge([...merges, item.id]);
                            say(
                              "Save changes to confirm the merge. Review the combined text.",
                            );
                          }}
                        >
                          <option value="">Choose a continuation…</option>
                          {candidates
                            .filter(
                              (st) =>
                                st.id !== selected.id &&
                                !merges.includes(st.id),
                            )
                            .map((st) => (
                              <option key={st.id} value={st.id}>
                                P{st.regions[0].page} · {st.headline}
                              </option>
                            ))}
                        </select>
                      </label>
                    )}
                    {boxes.map((r, i) => (
                      <div className="crop" key={i}>
                        <Preview box={r} url={backend + path + r.page} />
                        <div className="bounds">
                          {(["x", "y", "w", "h"] as const).map((k) => (
                            <label key={k}>
                              {k.toUpperCase()} %
                              <input
                                type="number"
                                step=".1"
                                value={+(100 * r[k]).toFixed(2)}
                                onChange={(e) =>
                                  resize(i, k, Number(e.target.value))
                                }
                              />
                            </label>
                          ))}
                        </div>
                        <div className="row">
                          <button onClick={() => go(r.page)}>
                            {i + 1} · P{r.page}
                          </button>
                          {i > 0 && (
                            <button
                              onClick={() => {
                                const copy = [...boxes];
                                [copy[i - 1], copy[i]] = [copy[i], copy[i - 1]];
                                set(copy);
                              }}
                            >
                              Move up
                            </button>
                          )}
                          {selected && (
                            <button
                              disabled={
                                r.h < 0.01 || !title.trim() || !!merges.length
                              }
                              onClick={() => save("save", i)}
                            >
                              Split ½
                            </button>
                          )}
                          <button
                            onClick={() => set(boxes.filter((_, j) => i !== j))}
                          >
                            Remove
                          </button>
                        </div>
                      </div>
                    ))}
                  </fieldset>
                </>
              )}
            </>
          ) : (
            <>
              <h2>Verify newspaper</h2>
              <p>Check the masthead, edition and date against this issue.</p>
              <button onClick={() => decide("accept")}>
                Confirm issue
              </button>{" "}
              <button onClick={() => decide("reject")}>Reject</button>
            </>
          )}
        </aside>
      </div>
    </>
  );
}
function Preview({ box, url }: { box: Box; url: string }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const img = new Image();
    img.onload = () => {
      const canvas = ref.current;
      if (!canvas) return;
      const w = img.width * box.w,
        h = img.height * box.h,
        scale = Math.min(600 / w, 460 / h);
      canvas.width = Math.max(1, Math.round(w * scale));
      canvas.height = Math.max(1, Math.round(h * scale));
      canvas
        .getContext("2d")
        ?.drawImage(
          img,
          img.width * box.x,
          img.height * box.y,
          w,
          h,
          0,
          0,
          canvas.width,
          canvas.height,
        );
    };
    img.src = url;
    return () => {
      img.onload = null;
    };
  }, [box, url]);
  return <canvas ref={ref} style={{ maxWidth: "100%", maxHeight: 230 }} />;
}
