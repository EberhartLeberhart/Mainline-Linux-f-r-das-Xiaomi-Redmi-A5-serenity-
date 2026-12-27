// SPDX-License-Identifier: GPL-2.0-only
/*
 * trusty-pm: keep a CPU out of deep idle while trusty is resident on it.
 *
 * Redmi A5 (UMS9230): the deep idle state "cpu-pd" powers the core down, and
 * trusty's timer on that core dies with it. A trusty thread that sleeps there
 * (kernelbootcp: "sleep 50ms") never wakes up again.
 *
 * Unisoc's Android kernel (drivers/trusty/trusty-pm.c) asks trusty in the
 * PSCI CPU_SUSPEND path through a vendor hook:
 *
 *	resident = !trusty_fast_call32(NULL, SMC_FC_CPU_CAN_DOWN, cpu, 0, 0);
 *	if (resident) deny the suspend (-EPERM)
 *
 * Note the meaning of the answer: 0 = trusty is RESIDENT, the CPU must stay
 * up; anything else = the CPU may power down. The first version of this file
 * (Nov. 2026) read it the other way round.
 *
 * Mainline equivalent without vendor hooks: cpuidle-psci calls cpu_pm_enter()
 * right before psci_cpu_suspend_enter(), and a CPU PM notifier that returns
 * NOTIFY_BAD aborts the power-down. We ask trusty there, for this CPU only,
 * exactly like Unisoc does.
 */

#include <linux/cpu_pm.h>
#include <linux/limits.h>
#include <asm/barrier.h>
#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/smp.h>
#include <linux/cpumask.h>
#include <linux/moduleparam.h>
#include <linux/trusty/smcall.h>
#include "trusty.h"	/* trusty_fast_call32_power(): plain SMC, safe in the idle path */

static bool sperren = true;
module_param(sperren, bool, 0644);
MODULE_PARM_DESC(sperren, "deny deep idle while trusty is resident (0 = only count the answers)");

static unsigned long verhindert;
module_param(verhindert, ulong, 0444);
MODULE_PARM_DESC(verhindert, "how often deep idle was denied because trusty was resident");

static unsigned long erlaubt;
module_param(erlaubt, ulong, 0444);
MODULE_PARM_DESC(erlaubt, "how often trusty allowed the power-down");

/* answers of SMC_FC_CPU_CAN_DOWN: [0] = 0 (resident), [1] = 1, [2] = other > 1, [3] = < 0 */
static unsigned long antworten[4];
static unsigned int antworten_n = 4;
module_param_array(antworten, ulong, &antworten_n, 0444);
MODULE_PARM_DESC(antworten, "answers: count of 0 (resident), 1, >1, <0");

static int letzte[NR_CPUS];
static unsigned int letzte_n = 8;
module_param_array(letzte, int, &letzte_n, 0444);
MODULE_PARM_DESC(letzte, "last answer per CPU");

static unsigned long pro_cpu[NR_CPUS];
static unsigned int pro_cpu_n = 8;
module_param_array(pro_cpu, ulong, &pro_cpu_n, 0444);
MODULE_PARM_DESC(pro_cpu, "deep idle denials per CPU");

static void zaehlen(unsigned long *z)
{
	WRITE_ONCE(*z, READ_ONCE(*z) + 1);
}

static int trusty_pm_notify(struct notifier_block *nb, unsigned long action,
			    void *unused)
{
	int cpu;
	s32 ret;

	if (action != CPU_PM_ENTER)
		return NOTIFY_OK;

	cpu = smp_processor_id();
	ret = trusty_fast_call32_power(SMC_FC_CPU_CAN_DOWN, cpu, 0, 0);

	if (cpu < NR_CPUS)
		WRITE_ONCE(letzte[cpu], ret);
	if (ret == 0)
		zaehlen(&antworten[0]);
	else if (ret == 1)
		zaehlen(&antworten[1]);
	else if (ret > 1)
		zaehlen(&antworten[2]);
	else
		zaehlen(&antworten[3]);

	if (ret != 0 || !READ_ONCE(sperren)) {
		zaehlen(&erlaubt);
		return NOTIFY_OK;
	}

	zaehlen(&verhindert);
	if (cpu < NR_CPUS)
		zaehlen(&pro_cpu[cpu]);
	/*
	 * Do what the shallow state (WFI) would do, so the idle loop does not
	 * spin: wait until an interrupt is pending (IRQs are masked here, like
	 * in cpu_do_idle()), then deny the power-down. Nothing has been saved
	 * or switched off yet, because we are the first notifier in the chain.
	 */
	dsb(sy);
	wfi();
	return NOTIFY_BAD;
}

static struct notifier_block trusty_pm_nb = {
	.notifier_call = trusty_pm_notify,
	/* run before GIC, arch timer etc. save or switch anything off */
	.priority = INT_MAX,
};

static int __init trusty_pm_init(void)
{
	int cpu = get_cpu();
	s32 ret = trusty_fast_call32_power(SMC_FC_CPU_CAN_DOWN, cpu, 0, 0);

	put_cpu();
	pr_info("trusty-pm: SMC_FC_CPU_CAN_DOWN on cpu %d -> %d (0 = resident), sperren=%d\n",
		cpu, ret, sperren);
	return cpu_pm_register_notifier(&trusty_pm_nb);
}

static void __exit trusty_pm_exit(void)
{
	cpu_pm_unregister_notifier(&trusty_pm_nb);
	pr_info("trusty-pm: denied %lu, allowed %lu\n", verhindert, erlaubt);
}

module_init(trusty_pm_init);
module_exit(trusty_pm_exit);
MODULE_DESCRIPTION("Keep CPUs out of deep idle while trusty is resident (Redmi A5, after Unisoc trusty-pm)");
MODULE_LICENSE("GPL");
