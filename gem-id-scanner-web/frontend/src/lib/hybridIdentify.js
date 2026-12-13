import { InferenceMode, Schema, getGenerativeModel } from "firebase/ai";
import { firebaseAI, firebaseConfigured, hybridSettings } from "@/lib/firebaseApp";
import { measureColors, shortlistMinerals } from "@/lib/colorShortlist";
import { PHOTO_CONSENT, getPhotoConsent } from "@/lib/photoConsent";

/** Highest confidence a colour-brief rank from Gemini Nano may claim. */
export const ON_DEVICE_CAP = 0.7;
/** Highest confidence any photo rank may claim. */
export const CLOUD_CAP = 0.96;

// Text in, text out. Used both to create the on-device session and to ask
// Chrome whether that model is already on this computer.
const DEVICE_CREATE_OPTIONS = {
  expectedInputs: [{ type: "text", languages: ["en"] }],
  expectedOutputs: [{ type: "text", languages: ["en"] }],
};

const JSON_SHAPE = '{"candidates":[{"id":"catalog id","confidence":0.0,"why":"one short sentence"}],"summary":"two sentences max"}';

const RANK_SCHEMA = {
  type: "object",
  properties: {
    candidates: {
      type: "array",
      items: {
        type: "object",
        properties: {
          id: { type: "string" },
          confidence: { type: "number" },
          why: { type: "string" },
        },
        required: ["id", "confidence", "why"],
      },
    },
    summary: { type: "string" },
  },
  required: ["candidates", "summary"],
};

let primed = null;

/**
 * Cloud response schema. Candidate ids are limited to catalog ids, so Gemini
 * cannot answer with a species the app does not know.
 */
export function catalogRankSchema(minerals) {
  return Schema.object({
    properties: {
      candidates: Schema.array({
        items: Schema.object({
          properties: {
            id: Schema.enumString({ enum: minerals.map((mineral) => mineral.id) }),
            confidence: Schema.number({ minimum: 0, maximum: CLOUD_CAP }),
            why: Schema.string(),
          },
        }),
      }),
      summary: Schema.string(),
    },
  });
}

function cloudParams(modelName, instructions, minerals) {
  const generationConfig = { responseMimeType: "application/json" };
  if (minerals?.length) generationConfig.responseSchema = catalogRankSchema(minerals);
  return { model: modelName, systemInstruction: instructions, generationConfig };
}

function textModel(modelName, instructions, minerals, mode = InferenceMode.PREFER_ON_DEVICE) {
  return getGenerativeModel(firebaseAI(), {
    mode,
    onDeviceParams: { createOptions: DEVICE_CREATE_OPTIONS, promptOptions: { responseConstraint: RANK_SCHEMA } },
    inCloudParams: cloudParams(modelName, instructions, minerals),
  });
}

function visionModel(modelName, instructions, minerals) {
  return getGenerativeModel(firebaseAI(), {
    mode: InferenceMode.ONLY_IN_CLOUD,
    inCloudParams: cloudParams(modelName, instructions, minerals),
  });
}

// Starts (or joins) the Gemini Nano download. Never lets its promise reject unhandled.
function warmDevice(model) {
  try {
    Promise.resolve(model.initializeDeviceModel(() => {})).catch(() => {});
  } catch {
    // No on-device support in this browser.
  }
}

/**
 * True only when Chrome reports the on-device model as already downloaded.
 * "downloadable" or "downloading" count as not ready, so a scan never waits
 * on a multi-gigabyte download.
 */
export async function deviceModelReady() {
  const provider = typeof window !== "undefined" ? window.LanguageModel : undefined;
  if (!provider || typeof provider.availability !== "function") return false;
  try {
    return (await provider.availability(DEVICE_CREATE_OPTIONS)) === "available";
  } catch {
    return false;
  }
}

/** Start the Gemini Nano download during the click that began the scan. */
export function primeDeviceModel() {
  if (!firebaseConfigured || primed || !firebaseAI()) return;
  try {
    primed = textModel("gemini-3.5-flash-lite", "Rank minerals from a colour brief. Reply with one JSON object and no markdown.");
    warmDevice(primed);
  } catch {
    primed = null;
  }
}

function catalogList(minerals) {
  return minerals.map((mineral) => `${mineral.id} (${mineral.name})`).join(", ");
}

function notesFor(shortlist) {
  return shortlist
    .slice(0, 6)
    .map(({ mineral }) => {
      const twins = (mineral.lookalikes || []).slice(0, 2).join(", ") || "none listed";
      return `${mineral.id}: ${mineral.name}. Lookalikes: ${twins}. ${mineral.diagnostic || ""}`.trim();
    })
    .join("\n");
}

function onDeviceInstructions(minerals, shortlist, colors) {
  const measured = colors.map((color) => `${color.color} ${Math.round(color.share * 100)}%`).join(", ") || "unmeasured";
  const hint = shortlist.map((item) => `${item.id} ${item.score}`).join(", ") || "none";
  return `You are a field mineralogist. You cannot see a photograph. Rank the specimen using only this measured colour brief: ${measured}.
Stage 1 colour shortlist (hint only): ${hint}.
Choose ids only from this catalog: ${catalogList(minerals)}.
Catalog notes:
${notesFor(shortlist)}
Rules:
- Never invent an id that is not in the catalog.
- Do not claim crystal habit, lustre, fracture, or zoning. You were not shown the photo.
- Confidence must never exceed 0.70. A colour brief cannot prove the species.
- Reply with one JSON object and no markdown, shaped as ${JSON_SHAPE}. Give 3 candidates, best first.`;
}

function cloudInstructions(minerals, shortlist, colors) {
  const measured = colors.map((color) => `${color.color} ${Math.round(color.share * 100)}%`).join(", ") || "unmeasured";
  const hint = shortlist.map((item) => `${item.id} ${item.score}`).join(", ") || "none";
  return `You are a field mineralogist. Identify the specimen in the attached photograph.
Measured colour: ${measured}. Stage 1 colour shortlist (hint only): ${hint}.
Choose ids only from this catalog: ${catalogList(minerals)}.
Catalog notes:
${notesFor(shortlist)}
Rules:
- Never invent an id that is not in the catalog.
- Confidence must never exceed 0.96. A photograph cannot prove hardness or streak.
- Reply with one JSON object and no markdown, shaped as ${JSON_SHAPE}. Give 3 to 5 candidates, best first.`;
}

export function parseRank(text) {
  if (!text) return null;
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  if (start < 0 || end <= start) return null;
  try {
    const parsed = JSON.parse(text.slice(start, end + 1));
    const candidates = Array.isArray(parsed.candidates) ? parsed.candidates : [];
    return { candidates, summary: typeof parsed.summary === "string" ? parsed.summary : "" };
  } catch {
    return null;
  }
}

function resolveMineral(raw, minerals) {
  const key = String(raw || "").trim().toLowerCase();
  if (!key) return null;
  return minerals.find((mineral) => mineral.id.toLowerCase() === key) || minerals.find((mineral) => mineral.name.toLowerCase() === key) || null;
}

function ranOnDevice(source) {
  return String(source || "").toUpperCase().includes("ON_DEVICE");
}

/**
 * Catalog candidates from a parsed model reply: known ids only, no repeats,
 * at most five, confidence clamped to [0, cap]. A reply in percent (85) is
 * read as 0.85. No floor is added, so a model's low score stays low.
 */
export function toCandidates(parsed, minerals, cap) {
  const seen = new Set();
  const candidates = [];
  for (const candidate of parsed?.candidates || []) {
    const mineral = resolveMineral(candidate.id || candidate.mineral_id || candidate.name, minerals);
    if (!mineral || seen.has(mineral.id)) continue;
    seen.add(mineral.id);
    let raw = Number(candidate.confidence);
    if (!Number.isFinite(raw) || raw < 0) raw = 0;
    if (raw > 1 && raw <= 100) raw /= 100;
    const confidence = Math.round(Math.min(raw, cap) * 1000) / 1000;
    candidates.push({ id: mineral.id, confidence, why: String(candidate.why || "").slice(0, 300) });
    if (candidates.length === 5) break;
  }
  return candidates;
}

function fileToInlineData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(String(reader.result).split(",")[1]);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

async function generate(model, parts) {
  const result = await model.generateContent(parts);
  const response = result.response;
  return {
    text: response.text(),
    onDevice: ranOnDevice(response.inferenceSource),
  };
}

function errorText(error, fallback) {
  return error instanceof Error && error.message ? error.message : fallback;
}

export const SHORTLIST_WHY = "Colour match only";

/**
 * The colour shortlist as a result. No model ranked it, so every candidate
 * carries confidence 0 and says it is a colour match. The colour score stays
 * in `shortlist` for anyone who wants to show it, but it is never presented
 * as an identification percentage.
 */
export function shortlistDraft(colors, shortlist, summary) {
  return {
    engine: "shortlist",
    model: "",
    summary:
      summary ||
      "No model returned a catalog rank. These are colour matches, not an identification, and carry no confidence. Run the separating tests to confirm.",
    candidates: shortlist.slice(0, 5).map((item) => ({ id: item.id, confidence: 0, why: SHORTLIST_WHY })),
    color_shortlist: colors,
    shortlist: shortlist.map(({ id, score }) => ({ id, score })),
  };
}

// One colour-brief rank. Returns null when the reply has no catalog candidate.
async function rankBrief(settings, minerals, shortlist, colors, mode) {
  const instructions = onDeviceInstructions(minerals, shortlist, colors);
  const model = textModel(settings.modelName, instructions, minerals, mode);
  if (mode === InferenceMode.PREFER_ON_DEVICE) warmDevice(model);
  const generated = await generate(model, `${instructions}\nNo photograph is attached.`);
  const onDevice = mode === InferenceMode.ONLY_ON_DEVICE || generated.onDevice;
  const parsed = parseRank(generated.text);
  const candidates = toCandidates(parsed, minerals, onDevice ? ON_DEVICE_CAP : CLOUD_CAP);
  if (!candidates.length) return null;
  return {
    engine: onDevice ? "on_device" : "cloud_text",
    model: onDevice ? "Gemini Nano" : settings.modelName,
    summary: parsed?.summary || "",
    candidates,
  };
}

// One photo rank in cloud Gemini. Returns null when the reply has no catalog candidate.
async function rankPhoto(file, settings, minerals, shortlist, colors) {
  const model = visionModel(settings.modelName, cloudInstructions(minerals, shortlist, colors), minerals);
  const data = await fileToInlineData(file);
  const generated = await generate(model, [
    "Identify the specimen in the attached photograph. Return the JSON object from your instructions.",
    { inlineData: { mimeType: file.type || "image/jpeg", data } },
  ]);
  const parsed = parseRank(generated.text);
  const candidates = toCandidates(parsed, minerals, CLOUD_CAP);
  if (!candidates.length) return null;
  return {
    engine: "cloud_vision",
    model: settings.modelName,
    summary: parsed?.summary || "Gemini examined the photograph through Firebase AI Logic.",
    candidates,
  };
}

/**
 * Stage 2 through Firebase AI Logic, with one model call per scan in the
 * common case.
 *
 * 1. Photo sharing allowed (see lib/photoConsent.js): one cloud Gemini vision
 *    call on the re-encoded photo. Before it, Gemini Nano ranks the colour
 *    brief only when that rank could actually be kept, that is, the Remote
 *    Config threshold is at or below the 0.70 on-device cap and Chrome says
 *    the model is already on this computer. That pass is free and local.
 * 2. Vision failed or returned no catalog id: use the Nano rank if one was
 *    made, otherwise one colour-brief text rank (Nano, else cloud text).
 * 3. Photo sharing declined or not chosen: the photo never goes to Gemini.
 *    One colour-brief text rank (Nano, else cloud Gemini with text only).
 * 4. Nothing usable: the colour shortlist, with no model confidence.
 *
 * Returns { engine, model, summary, candidates, color_shortlist, shortlist }
 * with engine one of on_device, cloud_text, cloud_vision, shortlist, or null
 * when Firebase is not configured.
 */
export async function identifyHybrid(file, minerals, options = {}) {
  const colors = await measureColors(file);
  const shortlist = shortlistMinerals(colors, minerals);
  if (!firebaseConfigured) return null;
  if (!firebaseAI()) {
    return shortlistDraft(
      colors,
      shortlist,
      "Gemini is turned off for this build because App Check is not set up. These are colour matches only, with no confidence. Run the separating tests to confirm.",
    );
  }

  const consent = options.photoConsent !== undefined ? options.photoConsent : getPhotoConsent();
  const photoAllowed = consent === PHOTO_CONSENT.ALLOW;
  const settings = await hybridSettings();
  const context = {
    color_shortlist: colors,
    shortlist: shortlist.map(({ id, score }) => ({ id, score })),
  };
  const failures = [];
  let deviceRank = null;
  let triedDevice = false;

  if (photoAllowed && settings.threshold <= ON_DEVICE_CAP && (await deviceModelReady())) {
    triedDevice = true;
    try {
      deviceRank = await rankBrief(settings, minerals, shortlist, colors, InferenceMode.ONLY_ON_DEVICE);
    } catch (error) {
      failures.push(errorText(error, "Gemini Nano could not rank the colour brief."));
    }
    if (deviceRank && deviceRank.candidates[0].confidence >= settings.threshold) {
      return { ...deviceRank, ...context };
    }
  }

  if (photoAllowed) {
    try {
      const photoRank = await rankPhoto(file, settings, minerals, shortlist, colors);
      if (photoRank) return { ...photoRank, ...context };
      failures.push("Gemini returned no catalog candidate for the photo.");
    } catch (error) {
      failures.push(errorText(error, "The photo call failed."));
    }
  }

  if (deviceRank) return { ...deviceRank, ...context };

  try {
    // Nano was already asked above, so a second try goes straight to the cloud.
    const mode = triedDevice ? InferenceMode.ONLY_IN_CLOUD : InferenceMode.PREFER_ON_DEVICE;
    const textRank = await rankBrief(settings, minerals, shortlist, colors, mode);
    if (textRank) return { ...textRank, ...context };
  } catch (error) {
    failures.push(errorText(error, "The colour brief call failed."));
  }

  const draft = shortlistDraft(
    colors,
    shortlist,
    photoAllowed
      ? undefined
      : "Photos stay on this computer, and no model returned a catalog rank from the colour brief. These are colour matches only, with no confidence. Run the separating tests to confirm.",
  );
  if (failures.length) draft.summary = `${draft.summary} ${failures.join(" ")}`.slice(0, 800);
  return draft;
}
