// SPDX-License-Identifier: GPL-2.0-only
/* Hold the WN8030 powered and awake while the Fedora updater owns the bus.
 * No input IRQ handler or raw command interface. Loaded only for maintenance.
 */
#include <linux/gpio/consumer.h>
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>

struct folio_power {
	struct gpio_desc *reset;
	struct gpio_desc *wake;
};

static int folio_power_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct folio_power *power;
	int ret;

	if (client->addr != 0x4c ||
	    !of_device_is_compatible(dev->of_node, "xiaomi,liuqin-keyboard"))
		return -ENODEV;
	power = devm_kzalloc(dev, sizeof(*power), GFP_KERNEL);
	if (!power)
		return -ENOMEM;
	power->reset = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(power->reset))
		return PTR_ERR(power->reset);
	power->wake = devm_gpiod_get(dev, "wake", GPIOD_OUT_LOW);
	if (IS_ERR(power->wake))
		return PTR_ERR(power->wake);
	ret = devm_regulator_get_enable(dev, "vdd");
	if (ret)
		return ret;
	gpiod_set_value_cansleep(power->reset, 0);
	gpiod_set_value_cansleep(power->wake, 1);
	i2c_set_clientdata(client, power);
	return 0;
}

static void folio_power_remove(struct i2c_client *client)
{
	struct folio_power *power = i2c_get_clientdata(client);

	gpiod_set_value_cansleep(power->wake, 0);
	gpiod_set_value_cansleep(power->reset, 1);
}

static const struct of_device_id folio_power_of_match[] = {
	{ .compatible = "xiaomi,liuqin-keyboard" }, { }
};
/* No MODULE_DEVICE_TABLE: normal boot must always choose hid-nanosic. */
static struct i2c_driver folio_power_driver = {
	.driver = {
		.name = "liuqin-folio-power",
		.of_match_table = folio_power_of_match,
	},
	.probe = folio_power_probe,
	.remove = folio_power_remove,
};
module_i2c_driver(folio_power_driver);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Liuqin folio firmware maintenance power");
