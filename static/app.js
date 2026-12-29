// Weight allocator: keeps sliders, number inputs, and the stacked bar in sync.
(function () {
  const form = document.getElementById("requirements-form");
  if (!form) return;

  const numbers = Array.from(form.querySelectorAll(".weight-input"));
  const ranges = Array.from(form.querySelectorAll(".weight-range"));
  const segs = Array.from(document.querySelectorAll("#weight-stack .seg[data-key]"));
  const sumEl = document.getElementById("weight-sum");
  const totalEl = sumEl.closest(".total");
  const statusEl = document.getElementById("weight-status");
  const submit = document.getElementById("submit");
  const balance = document.getElementById("balance");
  const workloadFields = Array.from(form.querySelectorAll("[data-workload-field]"));
  const budget = form.elements.max_budget;
  const target = Number(form.dataset.weightTotal);
  const tolerance = Number(form.dataset.weightTolerance);
  const scenarioField = document.getElementById("scenario-field");
  const presets = Array.from(document.querySelectorAll(".preset"));
  let scenarios = {};
  try {
    scenarios = JSON.parse(document.getElementById("scenario-data").textContent);
  } catch (_) { /* presets simply won't fill */ }

  const byKey = (list, key) => list.find((el) => el.dataset.key === key);
  const validWeight = (input) => input.validity.valid && Number.isFinite(input.valueAsNumber);
  const value = (input) => validWeight(input) ? input.valueAsNumber : 0;
  const total = () => numbers.reduce((sum, input) => sum + value(input), 0);
  const validTotal = (sum) => sum >= target - tolerance && sum <= target + tolerance;

  function validateBudget() {
    const amount = budget.valueAsNumber;
    const invalid = budget.value !== "" && (!Number.isFinite(amount) || amount <= 0);
    budget.setCustomValidity(invalid ? "Enter a positive amount or leave the budget blank." : "");
  }

  function render() {
    const sum = total();
    const scale = Math.max(sum, target);
    numbers.forEach((input) => {
      const key = input.dataset.key;
      const v = value(input);
      byKey(segs, key).style.width = (v / scale) * 100 + "%";
      const range = byKey(ranges, key);
      range.style.setProperty("--fill", v + "%");
    });
    sumEl.textContent = String(Math.round(sum * 100) / 100);
    const validWeights = numbers.every(validWeight);
    const ok = validWeights && validTotal(sum);
    totalEl.classList.toggle("is-off", !ok);
    statusEl.classList.toggle("is-off", !ok);
    submit.disabled = !ok;
    balance.hidden = !validWeights || ok || sum === 0;
    if (!validWeights) {
      statusEl.textContent = `Enter a weight between 0 and ${target}% for every criterion.`;
    } else if (ok) {
      statusEl.textContent = sum === target
        ? "Weights add up to 100%. Workload, budget, and evidence are checked after submission."
        : `Weights are within ${tolerance} percentage points of ${target}%. Workload, budget, and evidence are checked after submission.`;
    } else if (sum < target) {
      statusEl.textContent = `${Math.round((target - sum) * 100) / 100}% left to allocate.`;
    } else {
      statusEl.textContent = `${Math.round((sum - target) * 100) / 100}% over. Lower a weight or scale to 100%.`;
    }
  }

  function markCustom() {
    scenarioField.value = "custom";
    presets.forEach((p) => p.classList.remove("is-active"));
  }

  budget.addEventListener("input", validateBudget);
  workloadFields.forEach((input) => input.addEventListener("input", markCustom));
  numbers.forEach((input) => {
    input.addEventListener("input", () => {
      byKey(ranges, input.dataset.key).value = value(input);
      markCustom();
      render();
    });
  });
  ranges.forEach((range) => {
    range.addEventListener("input", () => {
      byKey(numbers, range.dataset.key).value = range.value;
      markCustom();
      render();
    });
  });

  // Scale every weight proportionally so the total is exactly 100.
  balance.addEventListener("click", () => {
    const sum = total();
    if (!sum || !numbers.every(validWeight)) return;
    const scaled = numbers.map((input) => Math.floor((value(input) / sum) * target));
    let remainder = target - scaled.reduce((a, b) => a + b, 0);
    const order = numbers
      .map((input, i) => ({ i, frac: (value(input) / sum) * target - scaled[i] }))
      .sort((a, b) => b.frac - a.frac);
    for (let k = 0; remainder > 0; k++, remainder--) scaled[order[k % order.length].i] += 1;
    numbers.forEach((input, i) => {
      input.value = scaled[i];
      byKey(ranges, input.dataset.key).value = scaled[i];
    });
    markCustom();
    render();
  });

  presets.forEach((button) => {
    button.addEventListener("click", () => {
      const spec = scenarios[button.dataset.preset];
      if (!spec) return;
      const f = spec.form;
      budget.value = f.max_budget;
      validateBudget();
      workloadFields.forEach((input) => { input.value = f[input.name]; });
      form.querySelectorAll('input[name="required_certification"]').forEach((radio) => {
        radio.checked = radio.value === (f.required_certification || "");
      });
      numbers.forEach((input) => {
        const v = f["weight_" + input.dataset.key];
        input.value = v;
        byKey(ranges, input.dataset.key).value = v;
      });
      scenarioField.value = button.dataset.preset;
      presets.forEach((p) => p.classList.toggle("is-active", p === button));
      render();
    });
  });

  form.addEventListener("submit", (event) => {
    if (!numbers.every(validWeight) || !validTotal(total())) {
      event.preventDefault();
      statusEl.focus?.();
    }
  });

  validateBudget();
  render();
})();
