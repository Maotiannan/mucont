import { expect, test } from "@playwright/test";

// These flows create synthetic data. Only an isolated, explicitly configured loopback site is eligible.
test("local login, customer preview, PI match and reload", async ({page, baseURL}, testInfo) => {
  if (!baseURL || !["127.0.0.1", "localhost"].includes(new URL(baseURL).hostname)
    || !process.env.MUCONT_TEST_PASSWORD || !process.env.MUCONT_TEST_ACCOUNT) {
    throw new Error("Use an isolated loopback application with synthetic credentials.");
  }
  const errors: string[] = [];
  const origin = new URL(baseURL).origin;
  await page.route("**/*", route => {
    if (new URL(route.request().url()).origin === origin) return route.continue();
    errors.push("unexpected external request");
    return route.abort();
  });
  page.on("pageerror", error => errors.push(error.name));
  page.on("response", r => {
    const path = new URL(r.url()).pathname;
    if (r.status() >= 400 && !(path.endsWith("/auth/verify") && r.status() === 401))
      errors.push(String(r.status()) + " " + path);
  });
  await page.goto(baseURL);
  await page.locator('input[name=email]').fill(process.env.MUCONT_TEST_ACCOUNT);
  await page.locator('input[name=password]').fill(process.env.MUCONT_TEST_PASSWORD);
  await page.locator('input[name=password]').press("Enter");
  await expect(page.getByRole("button",{name:"新建 PI",exact:true})).toBeVisible();
  await expect(page.locator('th[data-column-key="remark"]')).toContainText("备注");
  await expect(page.getByText("信保抬头",{exact:true})).toHaveCount(0);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
  await page.screenshot({path:testInfo.outputPath("pi.png")});
  if (page.viewportSize()!.width < 981) await page.locator('[aria-controls="business-navigation-drawer"]').click();
  await page.getByRole("button",{name:"设置",exact:true}).click();
  await page.getByRole("button",{name:/客户信息/}).first().click();
  await page.getByRole("button",{name:"新建客户",exact:true}).click();
  const key = "SAMPLE"+Date.now();
  await page.getByLabel("客户简称").fill(key);
  await page.getByLabel("公司名称").fill("Example Textiles");
  await page.getByLabel("订单别名").fill(key);
  await page.getByLabel("公司地址").fill("123 Example Street");
  await page.getByLabel("唛头",{exact:true}).fill("DEMO MARK");
  await page.getByRole("button",{name:"预览资料"}).click();
  await expect(page.getByRole("dialog")).toContainText("123 Example Street");
  await page.getByRole("button",{name:"确认保存"}).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByText(key,{exact:true}).first()).toBeVisible();
  await page.goto(baseURL+"?step=pi");
  await page.getByRole("button",{name:"新建 PI",exact:true}).click();
  await page.getByLabel("客户 ORDER NO").fill(key+"-07");
  await page.getByRole("button",{name:"匹配客户",exact:true}).click();
  await expect(page.getByLabel("客户地址",{exact:true})).toHaveValue("123 Example Street");
  await expect(page.getByLabel("唛头",{exact:true})).toHaveValue("DEMO MARK");
  await page.screenshot({path:testInfo.outputPath("matched.png")});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth-innerWidth)).toBeLessThanOrEqual(1);
  expect(errors).toEqual([]);
});
