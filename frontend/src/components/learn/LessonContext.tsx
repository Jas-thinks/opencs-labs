import { createContext, useContext } from "react";
import type { LearningEventKind } from "../../api/types";

/** What interactive blocks need to know about the lesson they are rendered in. */
export interface LessonContextValue {
  lessonSlug: string;
  /** Python namespace shared by every cell of this lesson. */
  namespace: string;
  /** Lesson datasets, mounted for every cell. */
  datasets: string[];
  stage: string;
  track: (kind: LearningEventKind, blockId?: string) => void;
  /** Exercise/debug block result, used for automatic lesson completion. */
  onCheck: (blockId: string, passed: boolean) => void;
  /** True once the block passed in this browser (persisted). */
  passed: (blockId: string) => boolean;
  /** Run every runnable code cell that comes before this one in the lesson (all stages). */
  runEarlier?: (blockId: string) => Promise<boolean>;
}

export const LessonContext = createContext<LessonContextValue | null>(null);

export function useLesson(): LessonContextValue | null {
  return useContext(LessonContext);
}
