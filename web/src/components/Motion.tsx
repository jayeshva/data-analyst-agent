import { useEffect, useState } from "react";

const reducedMotion = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Headline that types its first line once, then types, holds, erases and retypes a cycle of
 * second lines. Both lines keep their final size from the start, so nothing below jumps.
 */
export function TypedHeadline({ first, cycle, className = "" }: { first: string; cycle: string[]; className?: string }) {
  const still = reducedMotion();
  const [a, setA] = useState(still ? first.length : 0); // chars of line one shown
  const [i, setI] = useState(0); // which second line
  const [b, setB] = useState(still ? cycle[0].length : 0); // chars of it shown
  const [erasing, setErasing] = useState(false);

  useEffect(() => {
    if (still) return;
    if (a < first.length) {
      const t = setTimeout(() => setA(a + 1), 55);
      return () => clearTimeout(t);
    }
    const line = cycle[i];
    if (!erasing && b < line.length) {
      const t = setTimeout(() => setB(b + 1), b === 0 ? 350 : 45);
      return () => clearTimeout(t);
    }
    if (!erasing) {
      const t = setTimeout(() => setErasing(true), 2600); // hold the full line
      return () => clearTimeout(t);
    }
    if (b > 0) {
      const t = setTimeout(() => setB(b - 1), 22);
      return () => clearTimeout(t);
    }
    setErasing(false);
    setI((i + 1) % cycle.length);
  }, [a, b, i, erasing, still, first.length, cycle]);

  const longest = cycle.reduce((x, y) => (y.length > x.length ? y : x), "");
  const typingFirst = a < first.length;
  const caret = <span className="ml-0.5 inline-block h-[0.9em] w-[3px] translate-y-[0.1em] animate-blink rounded-full bg-moss-500" />;

  return (
    <h1 className={className} aria-label={`${first} ${cycle[0]}`}>
      <span aria-hidden className="grid">
        <span className="invisible col-start-1 row-start-1">{first}</span>
        <span className="col-start-1 row-start-1">
          {first.slice(0, a)}
          {typingFirst && !still && caret}
        </span>
      </span>
      <span aria-hidden className="grid text-ink-faint">
        <span className="invisible col-start-1 row-start-1">{longest}</span>
        <span className="col-start-1 row-start-1">
          {cycle[i].slice(0, b)}
          {!typingFirst && !still && caret}
        </span>
      </span>
    </h1>
  );
}

/** Playful words shown while the agent works; they rotate, with the time spent so far. */
const WORDS = [
  "Pondering", "Crunching", "Sifting", "Noodling", "Wrangling", "Tabulating", "Pivoting",
  "Percolating", "Cross-checking", "Spelunking", "Tallying", "Untangling", "Distilling",
  "Number-munching", "Squinting at outliers", "Joining the dots", "Grouping-by", "Mulling",
  "Brewing insights", "Counting carefully", "Sleuthing", "Slicing and dicing",
];

export function WorkingWords({ className = "" }: { className?: string }) {
  const [word, setWord] = useState(() => Math.floor(Math.random() * WORDS.length));
  const [seconds, setSeconds] = useState(0);
  const [shown, setShown] = useState(true);

  useEffect(() => {
    const tick = setInterval(() => setSeconds((s) => s + 1), 1000);
    const swap = setInterval(() => {
      setShown(false);
      setTimeout(() => {
        setWord((w) => (w + 1 + Math.floor(Math.random() * (WORDS.length - 1))) % WORDS.length);
        setShown(true);
      }, 220);
    }, 2600);
    return () => {
      clearInterval(tick);
      clearInterval(swap);
    };
  }, []);

  return (
    <span className={`inline-flex items-baseline gap-1.5 ${className}`} role="status" aria-live="off">
      <span className={`bg-gradient-to-r from-moss-600 via-moss-500 to-moss-600 bg-[length:200%_100%] bg-clip-text font-medium text-transparent transition-opacity duration-200 motion-safe:animate-shimmer ${shown ? "opacity-100" : "opacity-0"}`}>
        {WORDS[word]}…
      </span>
      {seconds >= 3 && <span className="text-xs text-ink-faint tabular">{seconds}s</span>}
    </span>
  );
}
