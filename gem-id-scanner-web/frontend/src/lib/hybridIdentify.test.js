// The real firebase modules are ESM and talk to the network, so every module
// below the code under test is replaced with a factory. CRA's Jest config sets
// resetMocks, so the jest.fn implementations are set again in beforeEach.
const mockGetGenerativeModel = jest.fn();
const mockFirebaseAI = jest.fn();
const mockHybridSettings = jest.fn();
const mockMeasureColors = jest.fn();
const mockShortlistMinerals = jest.fn();
const mockRespond = jest.fn();

jest.mock("firebase/ai", () => ({
  InferenceMode: {
    PREFER_ON_DEVICE: "prefer_on_device",
    ONLY_ON_DEVICE: "only_on_device",
    ONLY_IN_CLOUD: "only_in_cloud",
    PREFER_IN_CLOUD: "prefer_in_cloud",
  },
  Schema: {
    object: (params) => ({ type: "object", ...params }),
    array: (params) => ({ type: "array", ...params }),
    string: (params = {}) => ({ type: "string", ...params }),
    enumString: (params) => ({ type: "string", format: "enum", ...params }),
    number: (params = {}) => ({ type: "number", ...params }),
  },
  getGenerativeModel: (...args) => mockGetGenerativeModel(...args),
}));

jest.mock("@/lib/firebaseApp", () => ({
  firebaseConfigured: true,
  firebaseAI: (...args) => mockFirebaseAI(...args),
  hybridSettings: (...args) => mockHybridSettings(...args),
}));

jest.mock("@/lib/colorShortlist", () => ({
  measureColors: (...args) => mockMeasureColors(...args),
  shortlistMinerals: (...args) => mockShortlistMinerals(...args),
}));

/* eslint-disable import/first */
import {
  CLOUD_CAP,
  ON_DEVICE_CAP,
  SHORTLIST_WHY,
  catalogRankSchema,
  identifyHybrid,
  parseRank,
  shortlistDraft,
  toCandidates,
} from "@/lib/hybridIdentify";
import { PHOTO_CONSENT, setPhotoConsent } from "@/lib/photoConsent";
/* eslint-enable import/first */

const MINERALS = [
  { id: "amethyst", name: "Amethyst", colors: ["purple"], lookalikes: ["fluorite"], diagnostic: "H 7." },
  { id: "fluorite", name: "Fluorite", colors: ["purple", "green"], lookalikes: ["amethyst"], diagnostic: "H 4." },
  { id: "quartz", name: "Quartz", colors: ["colorless"], lookalikes: [], diagnostic: "H 7." },
];
const COLORS = [{ color: "purple", hex: "#7c3ca8", share: 0.8 }];
const SHORTLIST = [
  { id: "amethyst", score: 0.8, mineral: MINERALS[0] },
  { id: "fluorite", score: 0.6, mineral: MINERALS[1] },
];

const reply = (body, inferenceSource = "in_cloud") => ({
  response: { text: () => JSON.stringify(body), inferenceSource },
});
const rank = (id, confidence) => ({ candidates: [{ id, confidence, why: "test" }], summary: "test summary" });

// Every model the code builds, with the params it was built with and the requests it sent.
let models;
const requests = () => models.flatMap((model) => model.generateContent.mock.calls.map(([request]) => ({ mode: model.params.mode, request })));
const isPhotoRequest = (request) => Array.isArray(request) && request.some((part) => part && part.inlineData);

function photo() {
  return new File(["fake jpeg bytes"], "specimen.jpg", { type: "image/jpeg" });
}

beforeEach(() => {
  window.localStorage.clear();
  delete window.LanguageModel;
  models = [];
  mockFirebaseAI.mockReturnValue({ app: "fake" });
  mockHybridSettings.mockResolvedValue({ modelName: "gemini-test", threshold: 0.75 });
  mockMeasureColors.mockResolvedValue(COLORS);
  mockShortlistMinerals.mockReturnValue(SHORTLIST);
  mockGetGenerativeModel.mockImplementation((ai, params) => {
    const model = {
      params,
      initializeDeviceModel: jest.fn(() => Promise.resolve()),
      generateContent: jest.fn(async (request) => mockRespond(params.mode, request)),
    };
    models.push(model);
    return model;
  });
});

describe("parseRank", () => {
  test("reads a JSON object wrapped in prose or code fences", () => {
    const parsed = parseRank('```json\n{"candidates":[{"id":"amethyst","confidence":0.8}],"summary":"Purple."}\n```');
    expect(parsed).toEqual({ candidates: [{ id: "amethyst", confidence: 0.8 }], summary: "Purple." });
  });

  test("returns null for empty or broken replies", () => {
    expect(parseRank("")).toBeNull();
    expect(parseRank(null)).toBeNull();
    expect(parseRank("no json here")).toBeNull();
    expect(parseRank("{ not: json }")).toBeNull();
  });

  test("defaults missing fields", () => {
    expect(parseRank('{"summary": 4}')).toEqual({ candidates: [], summary: "" });
  });
});

describe("toCandidates", () => {
  test("keeps catalog ids only, once each, and resolves names", () => {
    const parsed = {
      candidates: [
        { id: "unobtainium", confidence: 0.9 },
        { id: "Amethyst", confidence: 0.6, why: "purple" },
        { id: "amethyst", confidence: 0.5 },
        { name: "Fluorite", confidence: 0.3 },
      ],
    };
    expect(toCandidates(parsed, MINERALS, CLOUD_CAP)).toEqual([
      { id: "amethyst", confidence: 0.6, why: "purple" },
      { id: "fluorite", confidence: 0.3, why: "" },
    ]);
  });

  test("clamps to the cap and to zero, reads percents, and adds no floor", () => {
    const parsed = {
      candidates: [
        { id: "amethyst", confidence: 0.99 },
        { id: "fluorite", confidence: 85 },
        { id: "quartz", confidence: -2 },
      ],
    };
    expect(toCandidates(parsed, MINERALS, ON_DEVICE_CAP).map((c) => c.confidence)).toEqual([0.7, 0.7, 0]);
    expect(toCandidates({ candidates: [{ id: "fluorite", confidence: 85 }] }, MINERALS, CLOUD_CAP)[0].confidence).toBe(0.85);
    expect(toCandidates({ candidates: [{ id: "quartz", confidence: 0.01 }] }, MINERALS, CLOUD_CAP)[0].confidence).toBe(0.01);
    expect(toCandidates({ candidates: [{ id: "quartz" }] }, MINERALS, CLOUD_CAP)[0].confidence).toBe(0);
  });

  test("returns at most five and tolerates a null reply", () => {
    const many = Array.from({ length: 8 }, (_, i) => ({ id: `m${i}`, name: `M${i}` }));
    const parsed = { candidates: many.map((m) => ({ id: m.id, confidence: 0.1 })) };
    expect(toCandidates(parsed, many, CLOUD_CAP)).toHaveLength(5);
    expect(toCandidates(null, MINERALS, CLOUD_CAP)).toEqual([]);
  });
});

describe("catalogRankSchema", () => {
  test("limits ids to the catalog and confidence to 0.96", () => {
    const schema = catalogRankSchema(MINERALS);
    const item = schema.properties.candidates.items.properties;
    expect(item.id.enum).toEqual(["amethyst", "fluorite", "quartz"]);
    expect(item.confidence.maximum).toBe(0.96);
    expect(item.confidence.minimum).toBe(0);
  });
});

describe("shortlistDraft", () => {
  test("keeps the ranked ids and colour scores but claims no confidence", () => {
    const draft = shortlistDraft(COLORS, SHORTLIST);
    expect(draft.engine).toBe("shortlist");
    expect(draft.candidates).toEqual([
      { id: "amethyst", confidence: 0, why: SHORTLIST_WHY },
      { id: "fluorite", confidence: 0, why: SHORTLIST_WHY },
    ]);
    expect(draft.shortlist).toEqual([
      { id: "amethyst", score: 0.8 },
      { id: "fluorite", score: 0.6 },
    ]);
    expect(draft.summary).not.toMatch(/\d+\s*%/);
  });
});

describe("identifyHybrid flow", () => {
  test("photo allowed: one cloud vision call and no text call", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.82)));

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_vision");
    expect(result.model).toBe("gemini-test");
    expect(result.candidates).toEqual([{ id: "amethyst", confidence: 0.82, why: "test" }]);
    expect(result.color_shortlist).toEqual(COLORS);
    expect(result.shortlist).toEqual([
      { id: "amethyst", score: 0.8 },
      { id: "fluorite", score: 0.6 },
    ]);
    const sent = requests();
    expect(sent).toHaveLength(1);
    expect(sent[0].mode).toBe("only_in_cloud");
    expect(isPhotoRequest(sent[0].request)).toBe(true);
    const schema = models[0].params.inCloudParams.generationConfig.responseSchema;
    expect(schema.properties.candidates.items.properties.id.enum).toEqual(["amethyst", "fluorite", "quartz"]);
  });

  test("vision call fails: falls back to one colour-brief text rank", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockRespond.mockImplementation((mode, request) => {
      if (isPhotoRequest(request)) throw new Error("quota exceeded");
      return reply(rank("fluorite", 0.5));
    });

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_text");
    expect(result.candidates[0]).toEqual({ id: "fluorite", confidence: 0.5, why: "test" });
    const sent = requests();
    expect(sent).toHaveLength(2);
    expect(isPhotoRequest(sent[0].request)).toBe(true);
    expect(sent[1].mode).toBe("prefer_on_device");
    expect(isPhotoRequest(sent[1].request)).toBe(false);
  });

  test("vision returns no catalog id: falls back to the text rank, capped on device", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockRespond.mockImplementation((mode, request) =>
      isPhotoRequest(request) ? reply(rank("unobtainium", 0.9)) : reply(rank("amethyst", 0.9), "on_device"),
    );

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("on_device");
    expect(result.model).toBe("Gemini Nano");
    expect(result.candidates[0].confidence).toBe(0.7);
    expect(requests()).toHaveLength(2);
  });

  test.each([
    ["declined", PHOTO_CONSENT.DENY],
    ["not chosen yet", null],
  ])("photo %s: no vision call, the photo never reaches a model", async (_label, choice) => {
    if (choice) setPhotoConsent(choice);
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.6)));

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_text");
    const sent = requests();
    expect(sent).toHaveLength(1);
    expect(sent[0].mode).toBe("prefer_on_device");
    expect(sent.some(({ request }) => isPhotoRequest(request))).toBe(false);
    expect(models.every((model) => model.params.mode !== "only_in_cloud")).toBe(true);
  });

  test("an explicit photoConsent option overrides the stored choice", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.6)));

    await identifyHybrid(photo(), MINERALS, { photoConsent: PHOTO_CONSENT.DENY });

    expect(requests().some(({ request }) => isPhotoRequest(request))).toBe(false);
  });

  test("threshold above the 0.70 cap: Gemini Nano is not asked first even when it is on device", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    window.LanguageModel = { availability: jest.fn().mockResolvedValue("available") };
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.82)));

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_vision");
    expect(requests()).toHaveLength(1);
    expect(window.LanguageModel.availability).not.toHaveBeenCalled();
  });

  test("threshold within the cap and Nano on device: a confident Nano rank is kept, no cloud call", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockHybridSettings.mockResolvedValue({ modelName: "gemini-test", threshold: 0.6 });
    window.LanguageModel = { availability: jest.fn().mockResolvedValue("available") };
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.65), "on_device"));

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("on_device");
    const sent = requests();
    expect(sent).toHaveLength(1);
    expect(sent[0].mode).toBe("only_on_device");
    expect(isPhotoRequest(sent[0].request)).toBe(false);
  });

  test("Nano rank below the threshold: the photo goes to vision once", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockHybridSettings.mockResolvedValue({ modelName: "gemini-test", threshold: 0.6 });
    window.LanguageModel = { availability: jest.fn().mockResolvedValue("available") };
    mockRespond.mockImplementation((mode, request) =>
      isPhotoRequest(request) ? reply(rank("fluorite", 0.88)) : reply(rank("amethyst", 0.4), "on_device"),
    );

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_vision");
    expect(result.candidates[0].id).toBe("fluorite");
    expect(requests().map(({ mode }) => mode)).toEqual(["only_on_device", "only_in_cloud"]);
  });

  test("Nano still downloading: it is skipped and vision runs alone", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockHybridSettings.mockResolvedValue({ modelName: "gemini-test", threshold: 0.6 });
    window.LanguageModel = { availability: jest.fn().mockResolvedValue("downloading") };
    mockRespond.mockImplementation(() => reply(rank("amethyst", 0.82)));

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("cloud_vision");
    expect(requests()).toHaveLength(1);
  });

  test("every call fails: colour shortlist with no fabricated percentage", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockRespond.mockImplementation(() => {
      throw new Error("offline");
    });

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("shortlist");
    expect(result.candidates.map((c) => c.id)).toEqual(["amethyst", "fluorite"]);
    expect(result.candidates.every((c) => c.confidence === 0 && c.why === SHORTLIST_WHY)).toBe(true);
    expect(result.summary).toContain("offline");
  });

  test("Gemini off for this build: shortlist without any model call", async () => {
    setPhotoConsent(PHOTO_CONSENT.ALLOW);
    mockFirebaseAI.mockReturnValue(null);

    const result = await identifyHybrid(photo(), MINERALS);

    expect(result.engine).toBe("shortlist");
    expect(result.candidates.every((c) => c.confidence === 0)).toBe(true);
    expect(mockGetGenerativeModel).not.toHaveBeenCalled();
  });
});
