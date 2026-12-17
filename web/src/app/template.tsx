"use client";

import { useEffect } from "react";
import { motion, useReducedMotion } from "motion/react";

// The first page a visitor loads renders in its final state (no hidden-until-
// hydration content, so first paint is never delayed). After that the template
// re-mounts on each navigation with one short, quiet entrance. Under reduced
// motion there is no movement, only a brief opacity fade.
let hydrated = false;

export default function Template({ children }: { children: React.ReactNode }) {
  const reduce = useReducedMotion();
  const first = !hydrated;
  useEffect(() => { hydrated = true; }, []);
  return (
    <motion.div
      initial={first ? false : reduce ? { opacity: 0 } : { opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: reduce ? 0.12 : 0.18, ease: [0.25, 1, 0.5, 1] }}
    >
      {children}
    </motion.div>
  );
}
