// Only the carrier holds form values and the complete set of loaded options.
function carrier(field) {
  return field.locator('..').locator('select.ui-select-carrier');
}

async function choose(field, choice) {
  const list = field.locator('..').getByRole('listbox');
  if (typeof choice === 'object') {
    if (await field.getAttribute('aria-expanded') !== 'true') await field.click();
    await list.getByRole('option', { name: choice.label, exact: true }).click();
    return;
  }
  // Wait for async choices. An option without a value attribute uses its text.
  const select = await carrier(field).elementHandle();
  try {
    const match = await field.page().waitForFunction(([node, value]) => {
      const row = Array.from(node.options).find(option => option.value === value);
      return row && { index: row.index, name: row.label };
    }, [select, String(choice)]);
    const { index, name } = await match.jsonValue();
    await match.dispose();
    if (await field.getAttribute('aria-expanded') !== 'true') await field.click();
    // Different records can share a label. Require both the ID's row and its exact name.
    await list.getByRole('option').nth(index).and(list.getByRole('option', { name, exact: true })).click();
  } finally {
    await select.dispose();
  }
}

module.exports = { carrier, choose };
