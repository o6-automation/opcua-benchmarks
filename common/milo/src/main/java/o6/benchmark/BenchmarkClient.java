// SPDX-License-Identifier: AGPL-3.0-or-later
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU Affero General Public License as published
// by the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
// GNU Affero General Public License for more details.
//
// You should have received a copy of the GNU Affero General Public License
// along with this program. If not, see <https://www.gnu.org/licenses/>.
//
//    Copyright 2026 (c) Kevin Herron

package o6.benchmark;

import static org.eclipse.milo.opcua.stack.core.types.builtin.unsigned.Unsigned.uint;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.net.URI;
import java.security.KeyPair;
import java.security.cert.X509Certificate;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Semaphore;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;
import org.eclipse.milo.opcua.sdk.client.DiscoveryClient;
import org.eclipse.milo.opcua.sdk.client.OpcUaClient;
import org.eclipse.milo.opcua.sdk.client.OpcUaClientConfig;
import org.eclipse.milo.opcua.sdk.client.OpcUaClientConfigBuilder;
import org.eclipse.milo.opcua.sdk.client.identity.AnonymousProvider;
import org.eclipse.milo.opcua.stack.core.AttributeId;
import org.eclipse.milo.opcua.stack.core.channel.EncodingLimits;
import org.eclipse.milo.opcua.stack.core.security.CertificateValidator;
import org.eclipse.milo.opcua.stack.core.security.DefaultClientCertificateValidator;
import org.eclipse.milo.opcua.stack.core.security.MemoryCertificateQuarantine;
import org.eclipse.milo.opcua.stack.core.security.MemoryTrustListManager;
import org.eclipse.milo.opcua.stack.core.security.SecurityPolicy;
import org.eclipse.milo.opcua.stack.core.types.builtin.DataValue;
import org.eclipse.milo.opcua.stack.core.types.builtin.LocalizedText;
import org.eclipse.milo.opcua.stack.core.types.builtin.NodeId;
import org.eclipse.milo.opcua.stack.core.types.builtin.StatusCode;
import org.eclipse.milo.opcua.stack.core.types.builtin.Variant;
import org.eclipse.milo.opcua.stack.core.types.enumerated.MessageSecurityMode;
import org.eclipse.milo.opcua.stack.core.types.enumerated.TimestampsToReturn;
import org.eclipse.milo.opcua.stack.core.types.structured.EndpointDescription;
import org.eclipse.milo.opcua.stack.core.types.structured.ReadResponse;
import org.eclipse.milo.opcua.stack.core.types.structured.ReadValueId;
import org.eclipse.milo.opcua.stack.core.types.structured.WriteResponse;
import org.eclipse.milo.opcua.stack.core.types.structured.WriteValue;
import org.eclipse.milo.opcua.stack.core.util.EndpointUtil;

/**
 * Eclipse Milo throughput benchmark client implementing the shared benchmark wire contract.
 */
public final class BenchmarkClient {

  private static final String DEFAULT_ENDPOINT = "opc.tcp://127.0.0.1:4840";
  private static final String APPLICATION_URI = "urn:o6:benchmark:client";
  private static final int REQUEST_TIMEOUT_MS = 60_000;
  private static final long LCG_MULTIPLIER = 1664525L;
  private static final long LCG_INCREMENT = 1013904223L;
  private static final long LCG_MASK = 0xFFFFFFFFL;

  private BenchmarkClient() {}

  static final class Options {
    String endpoint = DEFAULT_ENDPOINT;
    String security = "None";
    String certificate = System.getenv("O6_BENCHMARK_CERTIFICATE");
    String privateKey = System.getenv("O6_BENCHMARK_PRIVATE_KEY");
    String trustCertificate;
    int iterations = 1000;
    int warmup = 100;
    int samples = 1;
    String worker = "sync";
    String operation = "read";
    int maxOutstanding = 1;
    int seed = 1;
    int batchSize = 1;
    int arraySize = 1;
    List<Integer> arraySizes = new ArrayList<>();

    static Options parse(String[] args) {
      Options options = new Options();
      for (int i = 0; i < args.length; i++) {
        String flag = args[i];
        if (i + 1 >= args.length) {
          throw new IllegalArgumentException(flag + " needs a value");
        }
        String value = args[++i];
        switch (flag) {
          case "--endpoint" -> options.endpoint = value;
          case "--security" -> {
            if (!value.equals("None") && !value.equals("Basic256Sha256")) {
              throw new IllegalArgumentException("unknown --security value: " + value);
            }
            options.security = value;
          }
          case "--certificate" -> options.certificate = value;
          case "--private-key" -> options.privateKey = value;
          case "--trust-certificate" -> options.trustCertificate = value;
          case "--iterations" -> options.iterations = parsePositive(flag, value);
          case "--warmup" -> options.warmup = parsePositive(flag, value);
          case "--samples" -> options.samples = parsePositive(flag, value);
          case "--worker" -> {
            if (!value.equals("sync") && !value.equals("async")) {
              throw new IllegalArgumentException("unknown --worker value: " + value);
            }
            options.worker = value;
          }
          case "--operation" -> {
            if (!value.equals("read") && !value.equals("write")) {
              throw new IllegalArgumentException("unknown --operation value: " + value);
            }
            options.operation = value;
          }
          case "--max-outstanding" -> options.maxOutstanding = parsePositive(flag, value);
          case "--seed" -> options.seed = parsePositive(flag, value);
          case "--batch-size" -> options.batchSize = parsePositive(flag, value);
          case "--array-size" -> options.arraySize = parsePositive(flag, value);
          case "--array-sizes" -> {
            for (String token : value.split(",")) {
              token = token.trim();
              if (token.isEmpty()) {
                continue;
              }
              int size = parsePositive(flag, token);
              if (!options.arraySizes.contains(size)) {
                options.arraySizes.add(size);
              }
            }
            if (options.arraySizes.size() > BenchmarkServer.MAX_ARRAY_SIZES) {
              throw new IllegalArgumentException("too many array sizes");
            }
          }
          default -> throw new IllegalArgumentException("unknown argument " + flag);
        }
      }

      if (options.samples != 1) {
        throw new IllegalArgumentException("workers require --samples 1");
      }
      if (options.batchSize > 1 && options.arraySize > 1) {
        throw new IllegalArgumentException("batched array access is unsupported");
      }
      if (options.arraySize > 1 && !options.arraySizes.contains(options.arraySize)) {
        throw new IllegalArgumentException("--array-size " + options.arraySize + " is missing from --array-sizes");
      }
      if (!options.security.equals("None")
          && (options.certificate == null
              || options.privateKey == null
              || options.trustCertificate == null)) {
        throw new IllegalArgumentException(
            "encrypted runs require --certificate, --private-key, and --trust-certificate");
      }
      return options;
    }

    private static int parsePositive(String flag, String value) {
      int parsed = Integer.parseInt(value);
      if (parsed <= 0) {
        throw new IllegalArgumentException(flag + " must be positive");
      }
      return parsed;
    }

    int depth() {
      return worker.equals("async") ? maxOutstanding : 1;
    }

    int arrayNodeId() {
      int index = arraySizes.indexOf(arraySize);
      if (index < 0) {
        throw new IllegalArgumentException("array size " + arraySize + " not found in --array-sizes");
      }
      return BenchmarkServer.ARRAY_FIRST_NODE_ID + index;
    }
  }

  /** LCG walker matching common/contract.h and common/contract.py. */
  static final class NodeCursor {
    private long state;

    NodeCursor(int seed) {
      this.state = seed & LCG_MASK;
    }

    int next() {
      state = (state * LCG_MULTIPLIER + LCG_INCREMENT) & LCG_MASK;
      return (int) (state % BenchmarkServer.NODE_COUNT);
    }
  }

  static final class Workload {
    private final OpcUaClient client;
    private final Options options;
    private final NodeCursor cursor;
    private final ReadValueId[] reads;
    private final WriteValue[] writes;
    private final int[] scalarWriteValues;
    private final TimestampsToReturn readTimestamps;

    Workload(OpcUaClient client, Options options) {
      this.client = client;
      this.options = options;
      this.cursor = new NodeCursor(options.seed);
      this.readTimestamps =
          (options.batchSize == 1 && options.arraySize == 1 && options.worker.equals("async"))
              ? TimestampsToReturn.Neither
              : TimestampsToReturn.Source;

      if (options.arraySize > 1) {
        NodeId nodeId = new NodeId(1, uint(options.arrayNodeId()));
        Integer[] payload = new Integer[options.arraySize];
        for (int i = 0; i < options.arraySize; i++) {
          payload[i] = i % 1000;
        }
        this.reads = new ReadValueId[] {new ReadValueId(nodeId, AttributeId.Value.uid(), null, null)};
        this.writes =
            new WriteValue[] {
              new WriteValue(nodeId, AttributeId.Value.uid(), null, DataValue.valueOnly(new Variant(payload)))
            };
        this.scalarWriteValues = new int[0];
      } else {
        this.reads = new ReadValueId[BenchmarkServer.NODE_COUNT];
        this.writes = new WriteValue[BenchmarkServer.NODE_COUNT];
        this.scalarWriteValues = new int[BenchmarkServer.NODE_COUNT];
        for (int i = 0; i < BenchmarkServer.NODE_COUNT; i++) {
          int numericId = BenchmarkServer.FIRST_NODE_ID + i;
          NodeId nodeId = new NodeId(1, uint(numericId));
          this.reads[i] = new ReadValueId(nodeId, AttributeId.Value.uid(), null, null);
          this.writes[i] =
              new WriteValue(nodeId, AttributeId.Value.uid(), null, DataValue.valueOnly(new Variant(numericId)));
          this.scalarWriteValues[i] = numericId;
        }
      }
    }

    private List<ReadValueId> nextReadBatch() {
      if (options.batchSize == 1) {
        int index = options.arraySize > 1 ? 0 : cursor.next();
        return List.of(reads[index]);
      }
      List<ReadValueId> batch = new ArrayList<>(options.batchSize);
      for (int i = 0; i < options.batchSize; i++) {
        batch.add(reads[cursor.next()]);
      }
      return batch;
    }

    private record WriteBatch(List<WriteValue> values, long sum) {}

    private WriteBatch nextWriteBatch() {
      if (options.arraySize > 1) {
        return new WriteBatch(List.of(writes[0]), options.arraySize);
      }
      if (options.batchSize == 1) {
        int index = cursor.next();
        return new WriteBatch(List.of(writes[index]), scalarWriteValues[index]);
      }
      List<WriteValue> batch = new ArrayList<>(options.batchSize);
      long sum = 0;
      for (int i = 0; i < options.batchSize; i++) {
        int index = cursor.next();
        batch.add(writes[index]);
        sum += scalarWriteValues[index];
      }
      return new WriteBatch(batch, sum);
    }

    private long validateRead(ReadResponse response) {
      checkGood(response.getResponseHeader().getServiceResult());
      DataValue[] results = response.getResults();
      if (results == null || results.length != options.batchSize) {
        throw new IllegalStateException("Read returned wrong result count");
      }
      for (DataValue dataValue : results) {
        checkGood(dataValue.getStatusCode());
        Object raw = dataValue.getValue().getValue();
        if (options.arraySize > 1) {
          if (!(raw instanceof Integer[] array) || array.length != options.arraySize) {
            throw new IllegalStateException("Read returned wrong Int32 array shape");
          }
        } else if (!(raw instanceof Integer)) {
          throw new IllegalStateException("Read returned a non-Int32 scalar");
        }
      }
      if (options.arraySize > 1) {
        Integer[] first = (Integer[]) results[0].getValue().getValue();
        return first[0] + (long) options.arraySize;
      }
      int first = (Integer) results[0].getValue().getValue();
      return first + (options.batchSize > 1 ? (long) options.batchSize : 0L);
    }

    private long validateWrite(WriteResponse response, long sum) {
      checkGood(response.getResponseHeader().getServiceResult());
      StatusCode[] results = response.getResults();
      if (results == null || results.length != options.batchSize) {
        throw new IllegalStateException("Write returned wrong result count");
      }
      for (StatusCode status : results) {
        checkGood(status);
      }
      return sum;
    }

    private static void checkGood(StatusCode status) {
      if (status == null || !status.isGood()) {
        throw new IllegalStateException("Bad OPC UA status: " + status);
      }
    }

    long runSync(int count) throws Exception {
      long checksum = 0;
      boolean isRead = options.operation.equals("read");
      for (int i = 0; i < count; i++) {
        if (isRead) {
          ReadResponse response = client.read(0.0, readTimestamps, nextReadBatch());
          checksum += validateRead(response);
        } else {
          WriteBatch batch = nextWriteBatch();
          WriteResponse response = client.write(batch.values());
          checksum += validateWrite(response, batch.sum());
        }
      }
      return checksum;
    }

    private CompletableFuture<Long> callAsync() {
      if (options.operation.equals("read")) {
        return client.readAsync(0.0, readTimestamps, nextReadBatch()).thenApply(this::validateRead);
      }
      WriteBatch batch = nextWriteBatch();
      return client
          .writeAsync(batch.values())
          .thenApply(response -> validateWrite(response, batch.sum()));
    }

    long runAsync(int count) throws Exception {
      Semaphore permits = new Semaphore(options.depth());
      AtomicLong checksum = new AtomicLong();
      AtomicReference<Throwable> failure = new AtomicReference<>();
      AtomicInteger active = new AtomicInteger(1);
      CountDownLatch finished = new CountDownLatch(1);

      for (int i = 0; i < count; i++) {
        permits.acquire();
        if (failure.get() != null) {
          permits.release();
          break;
        }
        active.incrementAndGet();
        CompletableFuture<Long> future;
        try {
          future = callAsync();
        } catch (Throwable error) {
          failure.compareAndSet(null, error);
          permits.release();
          if (active.decrementAndGet() == 0) {
            finished.countDown();
          }
          break;
        }
        future.whenComplete(
            (delta, error) -> {
              try {
                if (error != null) {
                  failure.compareAndSet(null, error);
                } else {
                  checksum.addAndGet(delta);
                }
              } finally {
                permits.release();
                if (active.decrementAndGet() == 0) {
                  finished.countDown();
                }
              }
            });
      }

      if (active.decrementAndGet() == 0) {
        finished.countDown();
      }
      finished.await();

      Throwable error = failure.get();
      if (error != null) {
        if (error instanceof Exception exception) {
          throw exception;
        }
        throw new RuntimeException(error);
      }
      return checksum.get();
    }

    long run(int count) throws Exception {
      return options.worker.equals("async") ? runAsync(count) : runSync(count);
    }
  }

  private static OpcUaClient connectClient(Options options) throws Exception {
    boolean secure = options.security.equals("Basic256Sha256");
    SecurityPolicy policy = secure ? SecurityPolicy.Basic256Sha256 : SecurityPolicy.None;
    MessageSecurityMode mode = secure ? MessageSecurityMode.SignAndEncrypt : MessageSecurityMode.None;

    List<EndpointDescription> endpoints = DiscoveryClient.getEndpoints(options.endpoint).get();
    EndpointDescription selected =
        endpoints.stream()
            .filter(
                endpoint ->
                    policy.getUri().equals(endpoint.getSecurityPolicyUri())
                        && mode == endpoint.getSecurityMode()
                        && endpoint.getEndpointUrl() != null
                        && endpoint.getEndpointUrl().startsWith("opc.tcp://"))
            .findFirst()
            .orElseThrow(
                () ->
                    new IllegalStateException(
                        "Server does not offer the requested security policy and mode: "
                            + options.security));

    URI requested = URI.create(options.endpoint);
    EndpointDescription endpoint =
        EndpointUtil.updateUrl(selected, requested.getHost(), requested.getPort());

    OpcUaClientConfigBuilder configBuilder =
        OpcUaClientConfig.builder()
            .setApplicationName(LocalizedText.english("o6 benchmark client"))
            .setApplicationUri(APPLICATION_URI)
            .setProductUri("urn:o6:benchmark")
            .setEndpoint(endpoint)
            .setIdentityProvider(AnonymousProvider.INSTANCE)
            .setRequestTimeout(uint(REQUEST_TIMEOUT_MS))
            .setSessionTimeout(uint(120_000))
            .setKeepAliveInterval(uint(REQUEST_TIMEOUT_MS))
            .setKeepAliveTimeout(uint(REQUEST_TIMEOUT_MS))
            .setEncodingLimits(new EncodingLimits(65535, 4096, BenchmarkServer.MAX_MESSAGE_SIZE, 128))
            .setMaxResponseMessageSize(uint(0));

    if (secure) {
      X509Certificate clientCert = BenchmarkServer.readCertificate(options.certificate);
      KeyPair keyPair =
          new KeyPair(clientCert.getPublicKey(), BenchmarkServer.readPrivateKey(options.privateKey));
      configBuilder.setCertificateIdentity(keyPair, clientCert);

      MemoryTrustListManager trustList = new MemoryTrustListManager();
      trustList.addTrustedCertificate(BenchmarkServer.readCertificate(options.trustCertificate));
      configBuilder.setCertificateValidator(
          new DefaultClientCertificateValidator(trustList, new MemoryCertificateQuarantine()));
    } else {
      configBuilder.setCertificateValidator(
          new CertificateValidator.InsecureCertificateValidator());
    }

    OpcUaClient client = OpcUaClient.create(configBuilder.build());
    client.connect();
    return client;
  }

  public static void main(String[] args) {
    OpcUaClient client = null;
    try {
      Options options = Options.parse(args);
      client = connectClient(options);
      Workload workload = new Workload(client, options);

      long checksum = workload.run(options.warmup);

      System.out.println("O6_BENCHMARK_READY");
      System.out.flush();

      BufferedReader stdin = new BufferedReader(new InputStreamReader(System.in));
      if (stdin.readLine() == null) {
        throw new IllegalStateException("benchmark barrier closed before release");
      }

      // HotSpot on Linux uses CLOCK_MONOTONIC for System.nanoTime().
      long start = System.nanoTime();
      checksum ^= workload.run(options.iterations);
      long end = System.nanoTime();

      long valuesPerOperation = (long) options.batchSize * options.arraySize;
      System.out.printf(
          "{\"benchmark\":\"%s/%s\",\"implementation\":\"milo\",\"operations\":%d,"
              + "\"values_per_operation\":%d,\"start_ns\":%d,\"end_ns\":%d,\"checksum\":\"%s\"}%n",
          options.operation,
          options.worker,
          options.iterations,
          valuesPerOperation,
          start,
          end,
          Long.toUnsignedString(checksum));
      System.out.flush();

      client.disconnect();
      System.exit(0);
    } catch (Throwable error) {
      error.printStackTrace(System.err);
      if (client != null) {
        try {
          client.disconnect();
        } catch (Throwable ignored) {
          // Exiting anyway.
        }
      }
      System.exit(1);
    }
  }
}
