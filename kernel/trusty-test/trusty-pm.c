// SPDX-License-Identifier: GPL-2.0-only
/*
 * trusty-pm: keep a CPU out of deep idle while trusty still has work on it.
 *
 * Redmi A5 (UMS9230): the deep idle state "cpu-pd-lit" powers the core down,
 * and trusty's own timer on that core dies with it. A trusty thread that sleeps
 * (e.g. kernelbootcp: "sleep 50ms") then never wakes up again.
 *
 * Unisoc's Android kernel solves this in trusty-pm.c with Android-only vendor
 * hooks in the PSCI code: before a CPU suspends, it asks trusty
 * (SMC_FC_CPU_CAN_DOWN) and denies the suspend if trusty is still resident.
 *
 * Mainline equivalent without patching the kernel: cpuidle-psci calls
 * cpu_pm_enter() before every power-down state and aborts the state if a
 * CPU PM notifier returns an error. We ask trusty there.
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

static unsigned long verhindert;	/* deep idle denied (trusty resident) */
module_param(verhindert, ulong, 0444);
MODULE_PARM_DESC(verhindert, "how often deep idle was denied because trusty was resident");

static unsigned long pro_cpu[NR_CPUS];	/* denials per CPU (CPU that wanted to sleep) */
static unsigned int pro_cpu_n = 8;
module_param_array(pro_cpu, ulong, &pro_cpu_n, 0444);
MODULE_PARM_DESC(pro_cpu, "deep idle denials per CPU");

static unsigned long resident_auf[NR_CPUS];	/* which CPU trusty reported as resident */
static unsigned int resident_auf_n = 8;
module_param_array(resident_auf, ulong, &resident_auf_n, 0444);
MODULE_PARM_DESC(resident_auf, "how often trusty reported each CPU as resident");

static bool alle;
module_param(alle, bool, 0644);
MODULE_PARM_DESC(alle, "deny deep idle on every CPU while trusty is resident on any CPU");

static unsigned long fehler;		/* trusty answered with an error */
module_param(fehler, ulong, 0444);
MODULE_PARM_DESC(fehler, "how often SMC_FC_CPU_CAN_DOWN returned an error (deep idle allowed then)");

static int trusty_pm_notify(struct notifier_block *nb, unsigned long action,
			    void *unused)
{
	s32 ret;

	if (action != CPU_PM_ENTER)
		return NOTIFY_OK;

	/* 0: CPU may power down; > 0: trusty is still resident on that CPU */
	if (alle) {
		int cpu;

		ret = 0;
		for_each_online_cpu(cpu) {
			s32 r = trusty_fast_call32_power(SMC_FC_CPU_CAN_DOWN,
							 cpu, 0, 0);
			if (r > 0) {
				WRITE_ONCE(resident_auf[cpu], READ_ONCE(resident_auf[cpu]) + 1);
				ret = r;
			} else if (r < 0 && ret == 0) {
				ret = r;
			}
		}
	} else {
		ret = trusty_fast_call32_power(SMC_FC_CPU_CAN_DOWN,
					       smp_processor_id(), 0, 0);
		if (ret > 0)
			WRITE_ONCE(resident_auf[smp_processor_id()],
				   READ_ONCE(resident_auf[smp_processor_id()]) + 1);
	}
	if (ret > 0) {
		WRITE_ONCE(verhindert, READ_ONCE(verhindert) + 1);
		WRITE_ONCE(pro_cpu[smp_processor_id()],
			   READ_ONCE(pro_cpu[smp_processor_id()]) + 1);
		/*
		 * Do what the shallow state (WFI) would do, so the idle loop
		 * does not spin: wait here until an interrupt is pending (we
		 * run with IRQs masked, like cpu_do_idle()), then deny the
		 * power-down. Nothing has been saved or disabled yet, because
		 * we are the first notifier in the chain.
		 */
		dsb(sy);
		wfi();
		return NOTIFY_BAD;
	}
	if (ret < 0)
		WRITE_ONCE(fehler, READ_ONCE(fehler) + 1);

	return NOTIFY_OK;
}

static struct notifier_block trusty_pm_nb = {
	.notifier_call = trusty_pm_notify,
	/* run before GIC, arch timer etc. save or switch anything off */
	.priority = INT_MAX,
};

static int __init trusty_pm_init(void)
{
	s32 ret = trusty_fast_call32_power(SMC_FC_CPU_CAN_DOWN,
					   raw_smp_processor_id(), 0, 0);

	pr_info("trusty-pm: SMC_FC_CPU_CAN_DOWN on cpu %d -> %d\n",
		raw_smp_processor_id(), ret);
	return cpu_pm_register_notifier(&trusty_pm_nb);
}

static void __exit trusty_pm_exit(void)
{
	cpu_pm_unregister_notifier(&trusty_pm_nb);
	pr_info("trusty-pm: deep idle denied %lu times, errors %lu\n",
		verhindert, fehler);
}

module_init(trusty_pm_init);
module_exit(trusty_pm_exit);
MODULE_DESCRIPTION("Keep CPUs out of deep idle while trusty is resident (Redmi A5 test)");
MODULE_LICENSE("GPL");
