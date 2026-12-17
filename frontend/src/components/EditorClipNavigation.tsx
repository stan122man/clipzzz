import { ArrowLeft, ArrowRight } from "lucide-react";

interface EditorClipNavigationProps {
  canNext: boolean;
  canPrevious: boolean;
  onNext: () => void;
  onPrevious: () => void;
}

export function EditorClipNavigation({
  canNext,
  canPrevious,
  onNext,
  onPrevious,
}: EditorClipNavigationProps) {
  return (
    <div aria-label="Clip navigation" className="editor-clip-navigation" role="group">
      <button aria-label="Previous clip" disabled={!canPrevious} onClick={onPrevious} title="Previous clip (P)" type="button"><ArrowLeft size={14} /></button>
      <button aria-label="Next clip" disabled={!canNext} onClick={onNext} title="Next clip (N)" type="button"><ArrowRight size={14} /></button>
    </div>
  );
}
