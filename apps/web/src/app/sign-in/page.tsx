import { signIn } from "../actions";

export default async function SignIn({ searchParams }: { searchParams: Promise<{ refused?: string }> }) {
  const { refused } = await searchParams;
  return (
    <section className="narrow">
      <h1>Sign in to approve</h1>
      <p>
        Paste your own token. It is in <code>data/approvers.json</code> in the project folder, next to your name.
      </p>
      {refused && <p role="alert" className="notice bad">That token was not accepted.</p>}
      <form action={signIn}>
        <label htmlFor="token">Approver token</label>
        <input id="token" name="token" type="password" autoComplete="off" required />
        <button type="submit">Sign in</button>
      </form>
    </section>
  );
}
