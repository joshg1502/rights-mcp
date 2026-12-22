import React from "react";
import {
  AbsoluteFill,
  Easing,
  Sequence,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

// ---------------------------------------------------------------------------
// Look and feel
// ---------------------------------------------------------------------------
const C = {
  bg: "#0A0E1A",
  panel: "#121829",
  panelEdge: "#1F2940",
  text: "#E8ECF6",
  dim: "#8A94AD",
  violet: "#8B5CF6",
  cyan: "#22D3EE",
  green: "#34D399",
  amber: "#FBBF24",
  red: "#F87171",
  slate: "#64748B",
};
const SANS =
  '-apple-system, BlinkMacSystemFont, "SF Pro Display", "Helvetica Neue", Inter, sans-serif';
const MONO = '"SF Mono", Menlo, "JetBrains Mono", monospace';
const GRADIENT = `linear-gradient(90deg, ${C.violet}, ${C.cyan})`;

// Scene lengths (30 fps)
const INTRO = 75;
const VALIDATE = 180;
const RECONCILE = 255;
const OUTRO = 90;
export const DEMO_DURATION = INTRO + VALIDATE + RECONCILE + OUTRO;

const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;

// ---------------------------------------------------------------------------
// Shared pieces
// ---------------------------------------------------------------------------
const Background: React.FC = () => {
  // Static on purpose: a moving glow changes every pixel and makes the GIF huge.
  const x = 50;
  const y = 30;
  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at ${x}% ${y}%, #1B1840 0%, ${C.bg} 55%)`,
      }}
    >
      <AbsoluteFill
        style={{
          backgroundImage:
            "linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px)",
          backgroundSize: "40px 40px",
          maskImage: "radial-gradient(circle at 50% 40%, black 20%, transparent 75%)",
        }}
      />
    </AbsoluteFill>
  );
};

/** Fades and lifts a scene in, and fades it out at the end. */
const Scene: React.FC<{ length: number; children: React.ReactNode }> = ({
  length,
  children,
}) => {
  const frame = useCurrentFrame();
  const opacity = interpolate(frame, [0, 10, length - 10, length], [0, 1, 1, 0], clamp);
  const lift = interpolate(frame, [0, 12], [18, 0], {
    ...clamp,
    easing: Easing.out(Easing.cubic),
  });
  return (
    <AbsoluteFill style={{ opacity, transform: `translateY(${lift}px)` }}>{children}</AbsoluteFill>
  );
};

/** Animated equaliser bars: the music motif. */
const Equaliser: React.FC<{ bars?: number; height?: number; width?: number; opacity?: number }> = ({
  bars = 28,
  height = 120,
  width = 520,
  opacity = 1,
}) => {
  const frame = useCurrentFrame();
  const gap = 6;
  const barW = (width - gap * (bars - 1)) / bars;
  return (
    <div style={{ display: "flex", alignItems: "center", gap, height, width, opacity }}>
      {Array.from({ length: bars }, (_, i) => {
        const v =
          0.55 +
          0.25 * Math.sin(frame / 5 + i * 0.7) +
          0.2 * Math.sin(frame / 9 - i * 1.3);
        const h = Math.max(0.12, Math.min(1, v)) * height;
        const t = i / (bars - 1);
        return (
          <div
            key={i}
            style={{
              width: barW,
              height: h,
              borderRadius: barW,
              background: `linear-gradient(180deg, ${C.cyan}, ${C.violet})`,
              opacity: 0.55 + 0.45 * Math.sin(Math.PI * t),
            }}
          />
        );
      })}
    </div>
  );
};

const Header: React.FC<{ step: string; title: string }> = ({ step, title }) => (
  <div style={{ display: "flex", alignItems: "center", gap: 14, marginBottom: 26 }}>
    <div
      style={{
        fontFamily: MONO,
        fontSize: 18,
        color: C.bg,
        background: GRADIENT,
        borderRadius: 8,
        padding: "4px 10px",
        fontWeight: 700,
      }}
    >
      {step}
    </div>
    <div style={{ fontFamily: SANS, fontSize: 24, color: C.dim, fontWeight: 600 }}>{title}</div>
  </div>
);

/** The user's message, typed out. */
const UserBubble: React.FC<{ text: React.ReactNode; plain: string; start?: number; speed?: number }> = ({
  text,
  plain,
  start = 0,
  speed = 1.6,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pop = spring({ frame: frame - start, fps, config: { damping: 16 } });
  const chars = Math.floor(Math.max(0, frame - start) * speed);
  const done = chars >= plain.length;
  return (
    <div style={{ display: "flex", justifyContent: "flex-end", marginBottom: 22 }}>
      <div
        style={{
          maxWidth: 600,
          background: "#262F4A",
          color: C.text,
          fontFamily: SANS,
          fontSize: 25,
          lineHeight: 1.4,
          padding: "16px 22px",
          borderRadius: "22px 22px 6px 22px",
          transform: `scale(${0.9 + 0.1 * pop})`,
          transformOrigin: "right bottom",
          opacity: pop,
        }}
      >
        {done ? text : plain.slice(0, chars)}
        {!done && <span style={{ color: C.cyan }}>▍</span>}
      </div>
    </div>
  );
};

/** "Claude used rights-mcp › tool", with a spinner that turns into a tick. */
const ToolChip: React.FC<{ tool: string; start: number; doneAt: number }> = ({
  tool,
  start,
  doneAt,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pop = spring({ frame: frame - start, fps, config: { damping: 14 } });
  const done = frame >= doneAt;
  return (
    <div
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: 12,
        border: `1.5px solid ${C.panelEdge}`,
        background: C.panel,
        borderRadius: 14,
        padding: "10px 16px",
        marginBottom: 20,
        opacity: pop,
        transform: `translateX(${(1 - pop) * -20}px)`,
      }}
    >
      {done ? (
        <div
          style={{
            width: 22,
            height: 22,
            borderRadius: 11,
            background: C.green,
            color: C.bg,
            fontSize: 15,
            fontWeight: 900,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          ✓
        </div>
      ) : (
        <div
          style={{
            width: 20,
            height: 20,
            borderRadius: 10,
            border: `3px solid ${C.panelEdge}`,
            borderTopColor: C.cyan,
            transform: `rotate(${frame * 18}deg)`,
          }}
        />
      )}
      <span style={{ fontFamily: SANS, fontSize: 20, color: C.dim }}>rights-mcp</span>
      <span style={{ fontFamily: MONO, fontSize: 20, color: C.text }}>{tool}</span>
    </div>
  );
};

const Footnote: React.FC<{ start: number; children: React.ReactNode }> = ({ start, children }) => {
  const frame = useCurrentFrame();
  const o = interpolate(frame, [start, start + 12], [0, 1], clamp);
  return (
    <div
      style={{
        fontFamily: SANS,
        fontSize: 20,
        color: C.dim,
        textAlign: "center",
        marginTop: 18,
        opacity: o,
      }}
    >
      {children}
    </div>
  );
};

const Mono: React.FC<{ children: React.ReactNode; color?: string }> = ({ children, color }) => (
  <span style={{ fontFamily: MONO, color: color ?? C.text }}>{children}</span>
);

// ---------------------------------------------------------------------------
// Scene 1: title
// ---------------------------------------------------------------------------
const Intro: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const title = spring({ frame: frame - 6, fps, config: { damping: 12 } });
  const tag = interpolate(frame, [22, 40], [0, 1], clamp);
  return (
    <Scene length={INTRO}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
        <Equaliser height={140} width={560} opacity={interpolate(frame, [0, 15], [0, 1], clamp)} />
        <div
          style={{
            marginTop: 36,
            fontFamily: SANS,
            fontWeight: 800,
            fontSize: 92,
            letterSpacing: -3,
            backgroundImage: GRADIENT,
            backgroundClip: "text",
            WebkitBackgroundClip: "text",
            color: "transparent",
            transform: `scale(${0.8 + 0.2 * title})`,
            opacity: title,
          }}
        >
          rights-mcp
        </div>
        <div
          style={{
            marginTop: 14,
            fontFamily: SANS,
            fontSize: 28,
            color: C.dim,
            textAlign: "center",
            lineHeight: 1.4,
            opacity: tag,
            transform: `translateY(${(1 - tag) * 10}px)`,
          }}
        >
          Music catalogue checks for Claude,
          <br />
          backed by MusicBrainz, not guesses.
        </div>
      </AbsoluteFill>
    </Scene>
  );
};

// ---------------------------------------------------------------------------
// Scene 2: validate_identifiers (real output)
// ---------------------------------------------------------------------------
const VALIDATION = [
  { code: "GBUM71029604", type: "ISRC", ok: true, note: "Valid" },
  { code: "T-034.524.680-2", type: "ISWC", ok: false, note: "Check digit is 2 but should be 1" },
  { code: "5099902987124", type: "EAN-13", ok: false, note: "Check digit is 4 but should be 5" },
];

const ValidationRow: React.FC<{ row: (typeof VALIDATION)[number]; start: number }> = ({
  row,
  start,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame: frame - start, fps, config: { damping: 15 } });
  const colour = row.ok ? C.green : C.red;
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        gap: 18,
        background: C.panel,
        border: `1.5px solid ${C.panelEdge}`,
        borderLeft: `5px solid ${colour}`,
        borderRadius: 14,
        padding: "16px 20px",
        marginBottom: 14,
        opacity: s,
        transform: `translateY(${(1 - s) * 24}px)`,
      }}
    >
      <div
        style={{
          width: 38,
          height: 38,
          flexShrink: 0,
          borderRadius: 19,
          background: `${colour}22`,
          color: colour,
          fontSize: 22,
          fontWeight: 900,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontFamily: SANS,
        }}
      >
        {row.ok ? "✓" : "✕"}
      </div>
      <div style={{ flex: 1 }}>
        <div style={{ display: "flex", alignItems: "baseline", gap: 12 }}>
          <Mono>
            <span style={{ fontSize: 24 }}>{row.code}</span>
          </Mono>
          <span style={{ fontFamily: SANS, fontSize: 17, color: C.dim, fontWeight: 700 }}>
            {row.type}
          </span>
        </div>
        <div style={{ fontFamily: SANS, fontSize: 19, color: colour, marginTop: 4 }}>
          {row.note}
        </div>
      </div>
    </div>
  );
};

const Validate: React.FC = () => {
  const plain = "Are these codes valid? GBUM71029604, T-034.524.680-2, 5099902987124";
  return (
    <Scene length={VALIDATE}>
      <AbsoluteFill style={{ padding: "70px 64px" }}>
        <Header step="01" title="Validate identifiers, offline" />
        <UserBubble
          plain={plain}
          start={4}
          speed={2.2}
          text={
            <>
              Are these codes valid?{" "}
              <span style={{ whiteSpace: "nowrap" }}>GBUM71029604,</span>{" "}
              <span style={{ whiteSpace: "nowrap" }}>T-034.524.680-2,</span>{" "}
              <span style={{ whiteSpace: "nowrap" }}>5099902987124</span>
            </>
          }
        />
        <ToolChip tool="validate_identifiers" start={40} doneAt={56} />
        {VALIDATION.map((row, i) => (
          <ValidationRow key={row.code} row={row} start={60 + i * 12} />
        ))}
        <Footnote start={104}>Check digits verified locally, no network needed</Footnote>
      </AbsoluteFill>
    </Scene>
  );
};

// ---------------------------------------------------------------------------
// Scene 3: reconcile_catalogue on examples/messy_catalogue.csv (real output)
// ---------------------------------------------------------------------------
const TITLES = [
  "Billie Jean",
  "Seven Nation Army",
  "Rolling in the Deep",
  "Hotel California",
  "Mr. Brightside",
  "Astronomy Domine",
  "Bohemian Rhapsody",
  "Under Pressure",
  "Wonderwall",
  "Crazy in Love",
  "Take On Me",
  "Blue Monday",
  "Dancing Queen",
  "Smells Like Teen Spirit",
  "Running Up That Hill",
];

const COUNTS = [
  { label: "Matched", n: 5, colour: C.green },
  { label: "Discrepancies", n: 10, colour: C.amber },
  { label: "Ambiguous", n: 2, colour: C.violet },
  { label: "Not found", n: 2, colour: C.slate },
  { label: "Invalid input", n: 1, colour: C.red },
];

const PROGRESS_START = 52;
const PROGRESS_END = 112;
const TALLY_START = 112;
const CARD_START = 172;

const Progress: React.FC = () => {
  const frame = useCurrentFrame();
  const p = interpolate(frame, [PROGRESS_START, PROGRESS_END], [0, 1], {
    ...clamp,
    easing: Easing.inOut(Easing.quad),
  });
  const rows = Math.round(p * 20);
  const title = TITLES[Math.min(TITLES.length - 1, Math.floor(p * TITLES.length))];
  const visible = interpolate(frame, [PROGRESS_START - 6, PROGRESS_START], [0, 1], clamp);
  return (
    <div style={{ opacity: visible, marginBottom: 22 }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontFamily: SANS,
          fontSize: 19,
          color: C.dim,
          marginBottom: 10,
        }}
      >
        <span>
          {rows < 20 ? (
            <>
              Checking <span style={{ color: C.text }}>{title}</span>…
            </>
          ) : (
            <span style={{ color: C.green }}>Done: report CSV written, your file untouched</span>
          )}
        </span>
        <Mono color={C.dim}>{rows}/20</Mono>
      </div>
      <div style={{ height: 10, borderRadius: 5, background: C.panelEdge, overflow: "hidden" }}>
        <div style={{ width: `${p * 100}%`, height: "100%", background: GRADIENT }} />
      </div>
    </div>
  );
};

const Tally: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <div
      style={{
        background: C.panel,
        border: `1.5px solid ${C.panelEdge}`,
        borderRadius: 16,
        padding: "18px 22px 8px",
        marginBottom: 18,
        opacity: interpolate(frame, [TALLY_START - 4, TALLY_START + 4], [0, 1], clamp),
      }}
    >
      {COUNTS.map((c, i) => {
        const s = spring({ frame: frame - TALLY_START - i * 6, fps, config: { damping: 18 } });
        return (
          <div key={c.label} style={{ display: "flex", alignItems: "center", marginBottom: 10 }}>
            <div style={{ width: 170, fontFamily: SANS, fontSize: 19, color: C.dim }}>{c.label}</div>
            <div style={{ flex: 1, height: 18 }}>
              <div
                style={{
                  width: `${(c.n / 10) * 100 * s}%`,
                  minWidth: s > 0.05 ? 8 : 0,
                  height: "100%",
                  borderRadius: 9,
                  background: c.colour,
                }}
              />
            </div>
            <div
              style={{
                width: 40,
                textAlign: "right",
                fontFamily: MONO,
                fontSize: 21,
                color: C.text,
                fontWeight: 700,
              }}
            >
              {Math.round(c.n * s)}
            </div>
          </div>
        );
      })}
    </div>
  );
};

const SuggestionCard: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame: frame - CARD_START, fps, config: { damping: 14 } });
  const strike = interpolate(frame, [CARD_START + 14, CARD_START + 24], [0, 100], clamp);
  return (
    <div
      style={{
        position: "relative",
        borderRadius: 16,
        padding: 2,
        background: GRADIENT,
        opacity: s,
        transform: `translateY(${(1 - s) * 30}px)`,
      }}
    >
      <div style={{ background: C.panel, borderRadius: 14, padding: "16px 20px" }}>
        <div style={{ fontFamily: SANS, fontSize: 17, color: C.dim, marginBottom: 8 }}>
          Row 20 · Running Up That Hill · Kate Bush
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 14, fontSize: 22 }}>
          <span style={{ position: "relative" }}>
            <Mono color={C.red}>T-010.000.000-0</Mono>
            <span
              style={{
                position: "absolute",
                left: 0,
                top: "52%",
                height: 2.5,
                width: `${strike}%`,
                background: C.red,
              }}
            />
          </span>
          <span style={{ color: C.dim, fontFamily: SANS }}>→</span>
          <Mono color={C.green}>T-010.003.164-8</Mono>
        </div>
        <div style={{ fontFamily: SANS, fontSize: 17, color: C.dim, marginTop: 8 }}>
          Suggested ISWC fill from MusicBrainz, with a link to check it
        </div>
      </div>
    </div>
  );
};

const Reconcile: React.FC = () => {
  const plain = "Check messy_catalogue.csv against MusicBrainz";
  return (
    <Scene length={RECONCILE}>
      <AbsoluteFill style={{ padding: "70px 64px" }}>
        <Header step="02" title="Reconcile a whole catalogue" />
        <UserBubble
          plain={plain}
          start={4}
          speed={2}
          text={
            <>
              Check <Mono color={C.cyan}>messy_catalogue.csv</Mono> against MusicBrainz
            </>
          }
        />
        <ToolChip tool="reconcile_catalogue" start={34} doneAt={PROGRESS_END} />
        <Progress />
        <Tally />
        <SuggestionCard />
      </AbsoluteFill>
    </Scene>
  );
};

// ---------------------------------------------------------------------------
// Scene 4: install line
// ---------------------------------------------------------------------------
const CHIPS = ["8 tools", "MusicBrainz", "Discogs", "Read-only", "1 req/s, cached"];

const Outro: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const box = spring({ frame: frame - 4, fps, config: { damping: 14 } });
  const cmd = "uvx rights-mcp";
  const chars = Math.floor(Math.max(0, frame - 12) * 0.9);
  const cursorOn = Math.floor(frame / 8) % 2 === 0;
  return (
    <Scene length={OUTRO}>
      <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
        <div
          style={{
            fontFamily: SANS,
            fontSize: 30,
            color: C.dim,
            marginBottom: 22,
            opacity: box,
          }}
        >
          Try it in Claude Desktop or Claude Code
        </div>
        <div
          style={{
            borderRadius: 20,
            padding: 2,
            background: GRADIENT,
            transform: `scale(${0.85 + 0.15 * box})`,
            opacity: box,
          }}
        >
          <div
            style={{
              background: C.panel,
              borderRadius: 18,
              padding: "26px 40px",
              minWidth: 470,
              fontFamily: MONO,
              fontSize: 44,
              color: C.text,
            }}
          >
            <span style={{ color: C.cyan }}>$ </span>
            {cmd.slice(0, chars)}
            <span style={{ opacity: cursorOn ? 1 : 0, color: C.violet }}>▍</span>
          </div>
        </div>
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            justifyContent: "center",
            gap: 10,
            marginTop: 34,
            maxWidth: 720,
          }}
        >
          {CHIPS.map((chip, i) => {
            const s = spring({ frame: frame - 30 - i * 4, fps, config: { damping: 15 } });
            return (
              <div
                key={chip}
                style={{
                  fontFamily: SANS,
                  fontSize: 20,
                  color: C.text,
                  border: `1.5px solid ${C.panelEdge}`,
                  background: C.panel,
                  borderRadius: 999,
                  padding: "8px 14px",
                  opacity: s,
                  transform: `translateY(${(1 - s) * 12}px)`,
                }}
              >
                {chip}
              </div>
            );
          })}
        </div>
        <div style={{ position: "absolute", bottom: 60 }}>
          <Equaliser height={50} width={380} bars={24} opacity={0.6} />
        </div>
      </AbsoluteFill>
    </Scene>
  );
};

// ---------------------------------------------------------------------------
export const Demo: React.FC = () => (
  <AbsoluteFill style={{ background: C.bg }}>
    <Background />
    <Sequence durationInFrames={INTRO}>
      <Intro />
    </Sequence>
    <Sequence from={INTRO} durationInFrames={VALIDATE}>
      <Validate />
    </Sequence>
    <Sequence from={INTRO + VALIDATE} durationInFrames={RECONCILE}>
      <Reconcile />
    </Sequence>
    <Sequence from={INTRO + VALIDATE + RECONCILE} durationInFrames={OUTRO}>
      <Outro />
    </Sequence>
  </AbsoluteFill>
);
