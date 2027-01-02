#include <vulkan/vulkan.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { VkResult r_ = (x); if (r_ != VK_SUCCESS) { fprintf(stderr, "fail %s: %d\n", #x, (int)r_); return 1; } } while (0)

static uint32_t find_mem(VkPhysicalDeviceMemoryProperties *mp, uint32_t bits, VkMemoryPropertyFlags want)
{
   for (uint32_t i = 0; i < mp->memoryTypeCount; i++) {
      if ((bits & (1u << i)) && (mp->memoryTypes[i].propertyFlags & want) == want)
         return i;
   }
   return UINT32_MAX;
}

int main(void)
{
   const uint32_t n = 256;
   const VkDeviceSize size = n * sizeof(uint32_t);
   VkInstance instance = VK_NULL_HANDLE;
   VkPhysicalDevice pd = VK_NULL_HANDLE;
   VkDevice dev = VK_NULL_HANDLE;
   VkQueue queue = VK_NULL_HANDLE;
   VkBuffer buf = VK_NULL_HANDLE;
   VkDeviceMemory mem = VK_NULL_HANDLE;
   VkShaderModule shader = VK_NULL_HANDLE;
   VkDescriptorSetLayout dsl = VK_NULL_HANDLE;
   VkPipelineLayout pl = VK_NULL_HANDLE;
   VkPipeline pipe = VK_NULL_HANDLE;
   VkDescriptorPool pool = VK_NULL_HANDLE;
   VkDescriptorSet ds = VK_NULL_HANDLE;
   VkCommandPool cp = VK_NULL_HANDLE;
   VkCommandBuffer cb = VK_NULL_HANDLE;

   VkApplicationInfo app = { VK_STRUCTURE_TYPE_APPLICATION_INFO };
   app.apiVersion = VK_API_VERSION_1_0;
   app.pApplicationName = "panvk-compute-proof";
   app.applicationVersion = 1;
   app.pEngineName = "panvk-compute-proof";
   app.engineVersion = 1;
   VkInstanceCreateInfo ici = { VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO };
   ici.pApplicationInfo = &app;
   CHECK(vkCreateInstance(&ici, NULL, &instance));

   uint32_t pdCount = 0;
   CHECK(vkEnumeratePhysicalDevices(instance, &pdCount, NULL));
   if (pdCount == 0) { fprintf(stderr, "no physical device\n"); return 1; }
   VkPhysicalDevice *pds = calloc(pdCount, sizeof(*pds));
   CHECK(vkEnumeratePhysicalDevices(instance, &pdCount, pds));
   pd = pds[0];

   VkPhysicalDeviceProperties props;
   vkGetPhysicalDeviceProperties(pd, &props);
   printf("device=%s api=%u.%u.%u\n", props.deviceName,
          VK_VERSION_MAJOR(props.apiVersion),
          VK_VERSION_MINOR(props.apiVersion),
          VK_VERSION_PATCH(props.apiVersion));

   uint32_t qfCount = 0;
   vkGetPhysicalDeviceQueueFamilyProperties(pd, &qfCount, NULL);
   VkQueueFamilyProperties *qfs = calloc(qfCount, sizeof(*qfs));
   vkGetPhysicalDeviceQueueFamilyProperties(pd, &qfCount, qfs);
   uint32_t qf = UINT32_MAX;
   for (uint32_t i = 0; i < qfCount; i++) {
      if (qfs[i].queueFlags & VK_QUEUE_COMPUTE_BIT) { qf = i; break; }
   }
   if (qf == UINT32_MAX) { fprintf(stderr, "no compute queue\n"); return 1; }
   printf("compute_queue_family=%u\n", qf);

   float prio = 1.0f;
   VkDeviceQueueCreateInfo qci = { VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO };
   qci.queueFamilyIndex = qf;
   qci.queueCount = 1;
   qci.pQueuePriorities = &prio;
   VkDeviceCreateInfo dci = { VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO };
   dci.queueCreateInfoCount = 1;
   dci.pQueueCreateInfos = &qci;
   CHECK(vkCreateDevice(pd, &dci, NULL, &dev));
   vkGetDeviceQueue(dev, qf, 0, &queue);

   VkBufferCreateInfo bci = { VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO };
   bci.size = size;
   bci.usage = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_SRC_BIT;
   bci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
   CHECK(vkCreateBuffer(dev, &bci, NULL, &buf));

   VkMemoryRequirements req;
   vkGetBufferMemoryRequirements(dev, buf, &req);
   VkPhysicalDeviceMemoryProperties mp;
   vkGetPhysicalDeviceMemoryProperties(pd, &mp);
   uint32_t mt = find_mem(&mp, req.memoryTypeBits,
                          VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT |
                          VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
   if (mt == UINT32_MAX) { fprintf(stderr, "no host-visible memory\n"); return 1; }
   VkMemoryAllocateInfo mai = { VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO };
   mai.allocationSize = req.size;
   mai.memoryTypeIndex = mt;
   CHECK(vkAllocateMemory(dev, &mai, NULL, &mem));
   CHECK(vkBindBufferMemory(dev, buf, mem, 0));

   void *mapped = NULL;
   CHECK(vkMapMemory(dev, mem, 0, size, 0, &mapped));
   memset(mapped, 0, size);
   vkUnmapMemory(dev, mem);

   FILE *f = fopen("/tmp/panvk_test.spv", "rb");
   if (!f) { perror("spv"); return 1; }
   fseek(f, 0, SEEK_END);
   long sz = ftell(f);
   fseek(f, 0, SEEK_SET);
   uint32_t *code = malloc((size_t)sz);
   if (fread(code, 1, (size_t)sz, f) != (size_t)sz) { fprintf(stderr, "short read\n"); return 1; }
   fclose(f);

   VkShaderModuleCreateInfo smci = { VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO };
   smci.codeSize = (size_t)sz;
   smci.pCode = code;
   CHECK(vkCreateShaderModule(dev, &smci, NULL, &shader));

   VkDescriptorSetLayoutBinding binding = { 0 };
   binding.binding = 0;
   binding.descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
   binding.descriptorCount = 1;
   binding.stageFlags = VK_SHADER_STAGE_COMPUTE_BIT;
   VkDescriptorSetLayoutCreateInfo dsli = { VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO };
   dsli.bindingCount = 1;
   dsli.pBindings = &binding;
   CHECK(vkCreateDescriptorSetLayout(dev, &dsli, NULL, &dsl));

   VkPipelineLayoutCreateInfo pli = { VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO };
   pli.setLayoutCount = 1;
   pli.pSetLayouts = &dsl;
   CHECK(vkCreatePipelineLayout(dev, &pli, NULL, &pl));

   VkPipelineShaderStageCreateInfo stage = { VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO };
   stage.stage = VK_SHADER_STAGE_COMPUTE_BIT;
   stage.module = shader;
   stage.pName = "main";
   VkComputePipelineCreateInfo cpci = { VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO };
   cpci.stage = stage;
   cpci.layout = pl;
   CHECK(vkCreateComputePipelines(dev, VK_NULL_HANDLE, 1, &cpci, NULL, &pipe));

   VkDescriptorPoolSize ps = { VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1 };
   VkDescriptorPoolCreateInfo dpci = { VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO };
   dpci.maxSets = 1;
   dpci.poolSizeCount = 1;
   dpci.pPoolSizes = &ps;
   CHECK(vkCreateDescriptorPool(dev, &dpci, NULL, &pool));
   VkDescriptorSetAllocateInfo dsai = { VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO };
   dsai.descriptorPool = pool;
   dsai.descriptorSetCount = 1;
   dsai.pSetLayouts = &dsl;
   CHECK(vkAllocateDescriptorSets(dev, &dsai, &ds));

   VkDescriptorBufferInfo dbi = { buf, 0, size };
   VkWriteDescriptorSet wds = { VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET };
   wds.dstSet = ds;
   wds.dstBinding = 0;
   wds.descriptorCount = 1;
   wds.descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
   wds.pBufferInfo = &dbi;
   vkUpdateDescriptorSets(dev, 1, &wds, 0, NULL);

   VkCommandPoolCreateInfo cpi = { VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO };
   cpi.queueFamilyIndex = qf;
   CHECK(vkCreateCommandPool(dev, &cpi, NULL, &cp));
   VkCommandBufferAllocateInfo cbai = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO };
   cbai.commandPool = cp;
   cbai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
   cbai.commandBufferCount = 1;
   CHECK(vkAllocateCommandBuffers(dev, &cbai, &cb));

   VkCommandBufferBeginInfo cbbi = { VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO };
   CHECK(vkBeginCommandBuffer(cb, &cbbi));
   vkCmdBindPipeline(cb, VK_PIPELINE_BIND_POINT_COMPUTE, pipe);
   vkCmdBindDescriptorSets(cb, VK_PIPELINE_BIND_POINT_COMPUTE, pl, 0, 1, &ds, 0, NULL);
   vkCmdDispatch(cb, n, 1, 1);
   CHECK(vkEndCommandBuffer(cb));

   VkSubmitInfo si = { VK_STRUCTURE_TYPE_SUBMIT_INFO };
   si.commandBufferCount = 1;
   si.pCommandBuffers = &cb;
   CHECK(vkQueueSubmit(queue, 1, &si, VK_NULL_HANDLE));
   CHECK(vkQueueWaitIdle(queue));

   uint32_t *out = NULL;
   CHECK(vkMapMemory(dev, mem, 0, size, 0, (void **)&out));
   uint32_t bad = 0;
   for (uint32_t i = 0; i < n; i++) {
      if (out[i] != i + 123u) bad++;
   }
   printf("results[0..3]=%u %u %u %u\n", out[0], out[1], out[2], out[3]);
   printf("checked=%u bad=%u\n", n, bad);
   vkUnmapMemory(dev, mem);

   printf(bad == 0 ? "COMPUTE_OK\n" : "COMPUTE_FAIL\n");
   return bad == 0 ? 0 : 1;
}
