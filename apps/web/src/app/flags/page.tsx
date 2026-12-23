import { api } from "../../lib/api";
import type { Flag } from "../../lib/types";
import { plain } from "../../lib/words";

export default async function Flags() {
  const flags = await api<Flag[]>("/flags");
  return (
    <>
      <h1>Flags</h1>
      <p>A flag makes the rules stricter for anything it touches. It cannot be removed.</p>
      {flags.length ? (
        <table>
          <thead><tr><th>Record</th><th>Concern</th><th>Raised by</th><th>Note</th></tr></thead>
          <tbody>
            {flags.map((f) => (
              <tr key={f.id}>
                <th scope="row">{f.record_id}</th>
                <td>{f.kind.replace(/_/g, " ")}</td>
                <td>{plain(f.raised_by)}</td>
                <td><bdi>{plain(f.note)}</bdi></td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p>No flags have been raised.</p>
      )}
    </>
  );
}
