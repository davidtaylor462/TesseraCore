"use client";

export default function Broken({ reset }: { error: Error; reset: () => void }) {
  return (
    <section role="alert" className="narrow">
      <h1>The control room could not load</h1>
      <p>Nothing on this screen is current. Check that the ledger is running (<code>make demo</code>).</p>
      <button type="button" onClick={reset}>Try again</button>
    </section>
  );
}
