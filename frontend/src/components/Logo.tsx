/** The Litfaßsäule: a round advertising column with its cap and a few posters. Drawn for a dark ground. */
export function Logo({ className }: { className?: string }) {
  return (
    <svg viewBox="6 2 20 28" className={className} aria-hidden="true">
      <path d="M16 3c4.6 0 8 2 8.6 4.6H7.4C8 5 11.4 3 16 3z" fill="#f1efe9" />
      <rect x="6.4" y="8.4" width="19.2" height="2" fill="#f1efe9" />
      <path d="M8.4 11.4h15.2v14.2H8.4z" fill="#f1efe9" />
      <path d="M8.4 11.4h8.4v8.4H8.4z" fill="#d3222a" />
      <path d="M18 17.4h5.6v8.2H18z" fill="#f0b323" />
      <rect x="6.4" y="26.6" width="19.2" height="2.4" fill="#f1efe9" />
    </svg>
  );
}
