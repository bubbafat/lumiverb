import type { ReactNode } from "react";

const PICTURES = {
  heart: <path strokeLinecap="round" strokeLinejoin="round" d="M20.84 4.61a5.5 5.5 0 00-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 00-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 000-7.78z" />,
  filter: (
    <>
      <line x1="4" y1="6" x2="20" y2="6" />
      <line x1="7" y1="12" x2="17" y2="12" />
      <line x1="10" y1="18" x2="14" y2="18" />
    </>
  ),
  photo: (
    <>
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <circle cx="8.5" cy="10.5" r="1.5" />
      <path d="M21 15l-5-5L5 19" strokeLinecap="round" strokeLinejoin="round" />
    </>
  ),
};

interface EmptyBrowseProps {
  picture?: keyof typeof PICTURES;
  text: string;
  /** What puts something here. */
  hint?: string;
  children?: ReactNode;
}

/** In place of a browse page's grid when there's nothing to show in it. */
export function EmptyBrowse({ picture, text, hint, children }: EmptyBrowseProps) {
  return (
    <div className="flex flex-col items-center justify-center rounded-lg border border-gray-700/50 bg-gray-900/50 py-16 text-center px-6">
      {picture && (
        <svg className="mb-3 h-10 w-10 text-gray-600" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden>
          {PICTURES[picture]}
        </svg>
      )}
      <p className="text-sm text-gray-400">{text}</p>
      {hint && <p className="mt-1 text-xs text-gray-600">{hint}</p>}
      {children}
    </div>
  );
}
