"use server";

import { revalidatePath } from "next/cache";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { decide, type Result } from "../lib/decide";
import { COOKIE, whoIs } from "../lib/session";

const field = (form: FormData, name: string) => String(form.get(name) ?? "");

export async function signIn(form: FormData): Promise<void> {
  const token = field(form, "token").trim();
  if (!(await whoIs(token))) redirect("/sign-in?refused=1");
  (await cookies()).set(COOKIE, token, { httpOnly: true, sameSite: "strict", path: "/" });
  redirect("/");
}

export async function signOut(): Promise<void> {
  (await cookies()).delete(COOKIE);
  redirect("/sign-in");
}

export async function sendDecision(_previous: Result | null, form: FormData): Promise<Result> {
  const verdict = field(form, "verdict");
  if (verdict !== "approve" && verdict !== "decline") return { ok: false, message: "Nothing was sent." };
  const id = Number(field(form, "id"));
  const token = (await cookies()).get(COOKIE)?.value ?? "";
  const result = await decide(id, verdict, field(form, "action_hash"), field(form, "comment"), token);
  revalidatePath(`/queue/${id}`);
  return result;
}
