"use client";

import { createContext } from "react";
import type { Run } from "./useChanges";

/** The approve jobs of this session by change id: a change card reads its own to show progress. */
export const JobsContext = createContext<Record<number, Run>>({});
