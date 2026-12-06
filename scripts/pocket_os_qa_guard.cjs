"use strict";

const path = require("path");
const { URL } = require("url");
const { spawnSync } = require("child_process");

function verifyPocketOSLessonOwnership({ lessonId, teacherUsername, studentUsername }) {
  const result = spawnSync(
    process.env.PYTHON || "python3",
    [
      path.resolve(__dirname, "verify_pocket_os_fixture.py"),
      "--lesson-id", String(lessonId),
      "--teacher", teacherUsername,
      "--student", studentUsername,
    ],
    {
      cwd: path.resolve(__dirname, ".."),
      env: {
        ...process.env,
        BOOSTUDY_SKIP_DATABASE_BOOTSTRAP: "1",
        BOOSTUDY_BACKGROUND_WORKERS_ENABLED: "0",
      },
      encoding: "utf8",
    },
  );
  if (result.error || result.status !== 0) {
    throw new Error("The configured synthetic QA accounts must own the Pocket OS lesson in the approved disposable database.");
  }
}

function identityFor(databaseUrl) {
  if (!databaseUrl) throw new Error("DATABASE_URL is required for Pocket OS QA");
  if (databaseUrl.startsWith("sqlite:")) {
    const rawPath = decodeURIComponent(databaseUrl.replace(/^sqlite:\/\//, ""));
    if (!rawPath || rawPath.includes(":memory:")) throw new Error("In-memory SQLite is not a QA mutation target");
    return `sqlite:${path.resolve(rawPath)}`;
  }
  const socketUrl = databaseUrl.replace(/^(\w[\w+.-]*:\/\/[^/]+@)\//, "$1localhost/");
  const parsed = new URL(socketUrl);
  const database = decodeURIComponent(parsed.pathname.replace(/^\//, ""));
  const socket = parsed.searchParams.get("host") || "";
  const host = parsed.hostname || (socket.startsWith("/tmp/") ? "localhost" : "");
  const port = parsed.port || parsed.searchParams.get("port") || "";
  if (!host || !database) throw new Error("Database target is incomplete");
  let identity = `${parsed.protocol.replace(/:$/, "")}://${host.toLowerCase()}:${port}/${database}`;
  if (socket) identity += `?host=${encodeURIComponent(socket).replace(/%2F/g, "/")}`;
  return identity;
}

function loadPocketOSFixture() {
  const environment = (process.env.ENVIRONMENT || "").toLowerCase();
  if (!["local", "development", "dev", "test", "testing", "sandbox"].includes(environment)) {
    throw new Error("Pocket OS proof runs are limited to local/test environments");
  }
  if (process.env.BOOSTUDY_ALLOW_MUTATING_SCRIPTS !== "1" || process.env.BOOSTUDY_ALLOW_QA_FIXTURE_MUTATIONS !== "1") {
    throw new Error("Explicit mutation opt-ins are required for Pocket OS proof runs");
  }
  const identity = identityFor(process.env.DATABASE_URL);
  if (/([._-])(prod|production|live)([._-]|$)/i.test(identity)) throw new Error("Production-like database target is forbidden");
  if (identity.startsWith("sqlite:")) {
    if (!/([._-])(test|tests|qa|fixture|disposable)([._-]|$)/i.test(path.basename(identity.slice("sqlite:".length)))) {
      throw new Error("SQLite database name must identify a disposable test fixture");
    }
  } else {
    const parsed = new URL(identity);
    if (!["localhost", "127.0.0.1", "::1"].includes(parsed.hostname)) throw new Error("Database host must be loopback");
    if (!/([._-])(test|tests|qa|fixture|disposable)([._-]|$)/i.test(parsed.pathname.slice(1))) {
      throw new Error("Database name must identify a disposable test fixture");
    }
  }
  const allowlist = (process.env.BOOSTUDY_MUTATING_DATABASE_ALLOWLIST || "").split(";").map(value => value.trim());
  if (!allowlist.includes(identity) || process.env.BOOSTUDY_CONFIRM_MUTATING_DATABASE !== identity) {
    throw new Error("Exact database allowlist and confirmation are required");
  }
  if (process.env.BOOSTUDY_QA_BASE_URL !== "http://127.0.0.1:5000") {
    throw new Error("Pocket OS proof runs are restricted to http://127.0.0.1:5000");
  }
  const studentUsername = process.env.BOOSTUDY_QA_STUDENT_USERNAME || "";
  const teacherUsername = process.env.BOOSTUDY_QA_TEACHER_USERNAME || "";
  const password = process.env.BOOSTUDY_QA_PASSWORD || "";
  if (!/^qa_[a-z0-9_]{2,60}$/i.test(studentUsername) || !/^qa_[a-z0-9_]{2,60}$/i.test(teacherUsername) || studentUsername === teacherUsername) {
    throw new Error("Distinct QA-prefixed student and teacher usernames are required");
  }
  if (password.length < 16) throw new Error("A per-run QA password of at least 16 characters is required");
  const lessonId = Number(process.env.BOOSTUDY_QA_FIXTURE_LESSON_ID || "");
  if (!Number.isSafeInteger(lessonId) || lessonId <= 0 || process.env.BOOSTUDY_QA_CONFIRM_FIXTURE !== `lesson:${lessonId};database:${identity}`) {
    throw new Error("Confirm the exact disposable database and QA lesson fixture before running proofs");
  }
  verifyPocketOSLessonOwnership({ lessonId, teacherUsername, studentUsername });
  return { identity, lessonId, studentUsername, teacherUsername, password };
}

module.exports = { loadPocketOSFixture };
